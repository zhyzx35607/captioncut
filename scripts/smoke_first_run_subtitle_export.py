#!/usr/bin/env python3
"""用真实 CLI 验证首次字幕预览、偏移和烧录导出。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRAME_WIDTH = 320
FRAME_HEIGHT = 180


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    source_path = str(PROJECT_ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (source_path, environment.get("PYTHONPATH")) if path
    )
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_video(path: Path, *, expected_duration: float) -> None:
    require(path.is_file() and path.stat().st_size > 0, f"未生成有效视频文件：{path}")
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    metadata = json.loads(result.stdout)
    video_streams = [
        stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"{path} 应包含一个视频流：{metadata}")
    require(video_streams[0].get("width", 0) > 0, f"{path} 视频宽度无效：{metadata}")
    require(video_streams[0].get("height", 0) > 0, f"{path} 视频高度无效：{metadata}")
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.2,
        f"{path} 时长错误：{duration:.3f} 秒，预期 {expected_duration:.3f} 秒",
    )
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])


def bright_pixel_count(video: Path, timestamp: float) -> int:
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        check=False,
        capture_output=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"无法读取 {timestamp:.3f} 秒的视频帧：{result.stderr.decode(errors='replace')}"
        )
    expected_bytes = FRAME_WIDTH * FRAME_HEIGHT * 3
    require(len(result.stdout) == expected_bytes, f"视频帧大小无效：{len(result.stdout)} 字节")
    return sum(
        red > 150 and green > 150 and blue > 150
        for red, green, blue in zip(
            result.stdout[0::3], result.stdout[1::3], result.stdout[2::3], strict=True
        )
    )


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请先安装 FFmpeg 并确保它在 PATH 中。")

    captioncut = [sys.executable, "-m", "captioncut"]
    preview_help = run([*captioncut, "preview", "--help"])
    render_help = run([*captioncut, "render", "--help"])
    require("--offset" in preview_help.stdout, "captioncut preview 尚未提供 --offset。")
    require("--offset" in render_help.stdout, "captioncut render 尚未提供 --offset。")
    require("--srt-output" in render_help.stdout, "captioncut render 尚未提供 --srt-output。")

    with tempfile.TemporaryDirectory(prefix="captioncut-first-run-export-") as temporary:
        work_dir = Path(temporary)
        source = work_dir / "source.mp4"
        subtitles = work_dir / "captions.srt"
        preview = work_dir / "preview.mp4"
        rendered = work_dir / "rendered.mp4"
        corrected_srt = work_dir / "corrected.srt"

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
                f"color=c=0x263746:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d=4",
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
        subtitles.write_text(
            "1\n00:00:01,000 --> 00:00:01,500\nFIRST RUN EXPORT CHECK\n",
            encoding="utf-8",
        )
        source_hash = sha256(source)
        subtitle_hash = sha256(subtitles)
        offset = "0.75"

        preview_result = run(
            [
                *captioncut,
                "preview",
                str(source),
                "-s",
                str(subtitles),
                "--offset",
                offset,
                "--start",
                "0",
                "--duration",
                "3",
                "--font-size",
                "36",
                "--position-x",
                "50",
                "--position-y",
                "50",
                "-o",
                str(preview),
            ]
        )
        require(
            f"预览视频已导出：{preview}" in preview_result.stdout,
            f"预览命令未确认导出：{preview_result.stdout}",
        )
        probe_video(preview, expected_duration=3)
        require(
            bright_pixel_count(preview, 1.1) < 20,
            "偏移前的预览帧中仍可见字幕，字幕偏移未生效",
        )
        require(
            bright_pixel_count(preview, 1.9) > 20,
            "偏移后的预览帧中没有字幕，预览未正确显示字幕",
        )

        render_result = run(
            [
                *captioncut,
                "render",
                str(source),
                "-s",
                str(subtitles),
                "--offset",
                offset,
                "--srt-output",
                str(corrected_srt),
                "--font-size",
                "36",
                "--position-x",
                "50",
                "--position-y",
                "50",
                "-o",
                str(rendered),
            ]
        )
        require(
            f"视频已导出：{rendered}" in render_result.stdout,
            f"烧录命令未确认导出：{render_result.stdout}",
        )
        require(
            f"字幕文件已导出：{corrected_srt}" in render_result.stdout,
            f"SRT 命令未确认导出：{render_result.stdout}",
        )
        require(corrected_srt.is_file(), f"未生成校正后的字幕文件：{corrected_srt}")
        corrected = corrected_srt.read_text(encoding="utf-8")
        require(
            "00:00:01,750 --> 00:00:02,250\nFIRST RUN EXPORT CHECK" in corrected,
            f"导出的 SRT 未按 {offset} 秒偏移：{corrected}",
        )
        probe_video(rendered, expected_duration=4)
        require(
            bright_pixel_count(rendered, 1.9) > 20,
            "烧录成片的偏移后帧中没有字幕",
        )
        require(sha256(source) == source_hash, "预览或成片导出修改了输入视频")
        require(sha256(subtitles) == subtitle_hash, "预览或成片导出修改了输入字幕")

    print("首次字幕导出冒烟通过：偏移预览、字幕烧录、校正 SRT 和输入文件校验均符合预期。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.SubprocessError) as error:
        print(f"首次字幕导出冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
