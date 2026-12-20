#!/usr/bin/env python3
"""用真实 FFmpeg 和 CLI 验证按连续字幕范围剪辑及字幕归零。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRAME_WIDTH = 320
FRAME_HEIGHT = 180
FRAME_RATE = 24
SOURCE_DURATION = 4.0
CLIP_DURATION = 2.0
SOURCE_SRT = (
    "11\n00:00:00,125 --> 00:00:00,750\n范围之前，不应导出\n\n"
    "22\n00:00:01,125 --> 00:00:01,875\n保留第一条\nFirst retained line\n\n"
    "37\n00:00:02,250 --> 00:00:03,125\n保留第二条，空档不能压缩\n\n"
    "49\n00:00:03,375 --> 00:00:03,875\n范围之后，不应导出\n"
)
EXPECTED_CUES = [
    (1, 0, 750, "保留第一条\nFirst retained line"),
    (2, 1125, 2000, "保留第二条，空档不能压缩"),
]
TIMESTAMP_PATTERN = r"[0-9]{2}:[0-5][0-9]:[0-5][0-9],[0-9]{3}"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path
        for path in (str(PROJECT_ROOT / "src"), environment.get("PYTHONPATH"))
        if path
    )
    print(f"$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        cwd=PROJECT_ROOT,
        env=environment,
    )
    print(f"退出码：{result.returncode}", flush=True)
    print(f"stdout:\n{result.stdout}", flush=True)
    print(f"stderr:\n{result.stderr}", flush=True)
    require(result.returncode == 0, f"命令执行失败：{shlex.join(command)}")
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_video(path: Path, *, expected_duration: float) -> Fraction:
    require(path.is_file() and path.stat().st_size > 0, f"未生成有效视频：{path}")
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,avg_frame_rate:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    metadata = json.loads(result.stdout)
    video_streams = [
        stream
        for stream in metadata.get("streams", [])
        if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"应恰好包含一个视频流：{metadata}")
    video_stream = video_streams[0]
    require(video_stream.get("width") == FRAME_WIDTH, f"视频宽度错误：{metadata}")
    require(video_stream.get("height") == FRAME_HEIGHT, f"视频高度错误：{metadata}")
    frame_rate = Fraction(video_stream["avg_frame_rate"])
    require(frame_rate > 0, f"视频帧率必须大于零：{metadata}")
    require(frame_rate == FRAME_RATE, f"视频帧率应为 {FRAME_RATE}：{metadata}")
    duration = float(metadata["format"]["duration"])
    tolerance = float(1 / frame_rate)
    print(
        f"实测帧率 {frame_rate} FPS，时长 {duration:.6f} 秒，"
        f"预期 {expected_duration:.6f} 秒；允许一帧误差 {tolerance:.6f} 秒，"
        "测试源无音频，不增加音频封装余量。",
        flush=True,
    )
    require(
        abs(duration - expected_duration) <= tolerance,
        f"{path} 时长 {duration:.6f} 秒，预期 {expected_duration:.6f} 秒；"
        f"允许一帧误差（{tolerance:.6f} 秒），无额外音频封装余量",
    )
    return frame_rate


def timestamp_ms(timestamp: str) -> int:
    hours, minutes, remaining = timestamp.split(":")
    seconds, milliseconds = remaining.split(",")
    return (
        int(hours) * 3_600_000
        + int(minutes) * 60_000
        + int(seconds) * 1000
        + int(milliseconds)
    )


def read_srt_independently(path: Path) -> list[tuple[int, int, int, str]]:
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    require(bool(text.strip()), f"字幕文件为空：{path}")
    cues = []
    for position, block in enumerate(re.split(r"\n[ \t]*\n", text.strip()), start=1):
        lines = block.splitlines()
        require(len(lines) >= 3, f"第 {position} 条字幕格式错误：{block!r}")
        require(lines[0].isdigit(), f"第 {position} 条字幕编号不是整数")
        timing = re.fullmatch(
            f"({TIMESTAMP_PATTERN}) --> ({TIMESTAMP_PATTERN})", lines[1]
        )
        require(timing is not None, f"第 {position} 条字幕时间码格式错误")
        if timing is None:
            raise RuntimeError("字幕缺少有效时间码")
        start = timestamp_ms(timing.group(1))
        end = timestamp_ms(timing.group(2))
        require(start < end, f"第 {position} 条字幕应有正时长")
        cues.append((int(lines[0]), start, end, "\n".join(lines[2:])))
    return cues


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        require(shutil.which(binary) is not None, f"找不到 {binary}，请安装 FFmpeg。")
        run([binary, "-version"])

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(
        prefix="captioncut-subtitle-range-clip-", dir=temporary_root
    ) as temporary:
        work_dir = Path(temporary)
        source = work_dir / "原始 动态视频.mp4"
        subtitles = work_dir / "原始 多行字幕.srt"
        output = work_dir / "按字幕 范围片段.mp4"
        subtitle_output = work_dir / "归零 片段字幕.srt"

        run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=size={FRAME_WIDTH}x{FRAME_HEIGHT}:rate={FRAME_RATE}",
                "-t",
                str(SOURCE_DURATION),
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(source),
            ]
        )
        subtitles.write_text(SOURCE_SRT, encoding="utf-8")
        fingerprints = {path: sha256(path) for path in (source, subtitles)}
        try:
            source_frame_rate = probe_video(source, expected_duration=SOURCE_DURATION)
            run(
                [
                    sys.executable,
                    "-m",
                    "captioncut",
                    "subtitle-range-clip",
                    str(source),
                    "-s",
                    str(subtitles),
                    "--range",
                    "2:3",
                    "-o",
                    str(output),
                    "--subtitle-output",
                    str(subtitle_output),
                ]
            )
            output_frame_rate = probe_video(output, expected_duration=CLIP_DURATION)
            require(output_frame_rate == source_frame_rate, "片段改变了源视频帧率")
            run(["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"])
            require(subtitle_output.is_file(), "未导出归零后的 SRT 字幕")
            actual_cues = read_srt_independently(subtitle_output)
            require(
                actual_cues == EXPECTED_CUES,
                "导出应仅包含第 2–3 条字幕，编号连续、正文及顺序不变；"
                "毫秒时间应为 0–750 和 1125–2000，且保留字幕间空档。\n"
                f"实际：{actual_cues!r}",
            )
        finally:
            for source_path, fingerprint in fingerprints.items():
                require(source_path.is_file(), f"源文件被删除：{source_path}")
                require(sha256(source_path) == fingerprint, f"源文件字节改变：{source_path}")

    print(
        "字幕范围剪辑冒烟通过：从第 2–3 条截取 1.125–3.125 秒的连续片段，"
        "视频时长、帧率和完整解码正确；SRT 精确归零、正文顺序和间隙保留，"
        "中文含空格路径可用，源视频与字幕 SHA-256 均未改变。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError) as error:
        print(f"字幕范围剪辑冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
