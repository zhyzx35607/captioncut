#!/usr/bin/env python3
"""用真实视频、FFprobe 和 FFmpeg 验证按对白命中导出片段。"""

from __future__ import annotations

import hashlib
import json
import math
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
SAMPLE_GENERATOR = PROJECT_ROOT / "examples" / "dialogue_search" / "generate_sample.py"
SAMPLE_SUBTITLES = PROJECT_ROOT / "examples" / "dialogue_search" / "sample.srt"
TIMESTAMP = r"\d{2,}:\d{2}:\d{2},\d{3}"
FRAME_BYTES = 32 * 8 * 3


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment(temporary_root: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["TMPDIR"] = str(temporary_root)
    environment["PYTHONPATH"] = os.pathsep.join(
        path
        for path in (str(PROJECT_ROOT / "src"), environment.get("PYTHONPATH"))
        if path
    )
    return environment


def run(
    command: list[str],
    *,
    environment: dict[str, str],
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    print(f"$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        input=input_text,
        timeout=180,
    )
    print(f"退出码：{result.returncode}", flush=True)
    if result.stdout.strip():
        print(f"stdout:\n{result.stdout}", flush=True)
    if result.stderr.strip():
        print(f"stderr:\n{result.stderr}", flush=True)
    require(result.returncode == 0, f"命令执行失败：{shlex.join(command)}")
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def timestamp_ms(value: str) -> int:
    hours, minutes, remaining = value.split(":")
    seconds, milliseconds = remaining.split(",")
    return (
        int(hours) * 3_600_000
        + int(minutes) * 60_000
        + int(seconds) * 1_000
        + int(milliseconds)
    )


def read_srt_independently(path: Path) -> list[tuple[int, int, int, str]]:
    """独立解析 SRT，避免把待测实现的解析器同时当作断言依据。"""

    text = (
        path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    )
    require(bool(text.strip()), f"字幕文件为空：{path}")
    cues: list[tuple[int, int, int, str]] = []
    for position, block in enumerate(re.split(r"\n[ \t]*\n", text.strip()), start=1):
        lines = block.splitlines()
        require(len(lines) >= 3, f"第 {position} 条字幕格式错误：{block!r}")
        require(lines[0].strip().isdigit(), f"第 {position} 条字幕编号不是整数")
        timing = re.fullmatch(rf"({TIMESTAMP})\s+-->\s+({TIMESTAMP})", lines[1].strip())
        if timing is None:
            raise RuntimeError(f"第 {position} 条字幕时间码格式错误：{lines[1]!r}")
        start = timestamp_ms(timing.group(1))
        end = timestamp_ms(timing.group(2))
        require(start < end, f"第 {position} 条字幕应有正时长")
        cues.append((int(lines[0]), start, end, "\n".join(lines[2:])))
    return cues


def probe_video(path: Path, environment: dict[str, str]) -> dict[str, object]:
    require(path.is_file() and path.stat().st_size > 0, f"未生成有效视频：{path}")
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,avg_frame_rate,start_time:format=duration,start_time",
            "-of",
            "json",
            str(path),
        ],
        environment=environment,
    )
    try:
        metadata = json.loads(result.stdout)
        streams = metadata["streams"]
        video_streams = [
            stream for stream in streams if stream.get("codec_type") == "video"
        ]
        require(len(video_streams) == 1, f"应恰好包含一个视频流：{metadata}")
        video_stream = video_streams[0]
        duration = float(metadata["format"]["duration"])
        frame_rate = Fraction(video_stream["avg_frame_rate"])
        require(math.isfinite(duration) and duration > 0, f"视频时长无效：{metadata}")
        require(frame_rate > 0, f"视频帧率无效：{metadata}")
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise RuntimeError(f"ffprobe 没有返回可验证的视频元数据：{path}") from error
    return {
        "duration": duration,
        "frame_rate": frame_rate,
        "width": int(video_stream["width"]),
        "height": int(video_stream["height"]),
        "start_time": video_stream.get("start_time"),
        "format_start_time": metadata.get("format", {}).get("start_time"),
    }


def read_video_frames(path: Path, environment: dict[str, str]) -> list[bytes]:
    """解码顶部区域，保留足够区分样例四个场景的低分辨率像素。"""

    command = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(path),
        "-an",
        "-vf",
        "crop=iw:ih/4:0:0,scale=32:8:flags=area",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    print(f"$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command, cwd=PROJECT_ROOT, env=environment, capture_output=True, timeout=180
    )
    require(
        result.returncode == 0,
        f"视频画面解码失败：{result.stderr.decode('utf-8', errors='replace')}",
    )
    require(
        bool(result.stdout) and len(result.stdout) % FRAME_BYTES == 0,
        f"视频画面像素长度错误：{path}",
    )
    return [
        result.stdout[offset : offset + FRAME_BYTES]
        for offset in range(0, len(result.stdout), FRAME_BYTES)
    ]


def check_clip_video(
    path: Path,
    *,
    source_metadata: dict[str, object],
    source_frames: list[bytes],
    expected_start: float,
    expected_duration: float,
    environment: dict[str, str],
) -> None:
    metadata = probe_video(path, environment)
    require(metadata["width"] == source_metadata["width"], f"输出宽度改变：{metadata}")
    require(
        metadata["height"] == source_metadata["height"], f"输出高度改变：{metadata}"
    )
    require(
        metadata["frame_rate"] == source_metadata["frame_rate"],
        f"输出帧率改变：{metadata}",
    )
    frame_seconds = 1 / float(metadata["frame_rate"])
    tolerance = max(0.08, 2 * frame_seconds)
    actual_duration = float(metadata["duration"])
    require(
        abs(actual_duration - expected_duration) <= tolerance,
        f"{path} 时长 {actual_duration:.6f} 秒，预期 {expected_duration:.6f} 秒，"
        f"允许误差 {tolerance:.6f} 秒",
    )
    for key in ("start_time", "format_start_time"):
        value = metadata.get(key)
        if value is not None:
            require(
                abs(float(value)) <= 0.05, f"输出视频没有从零时间轴开始：{metadata}"
            )
    run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        environment=environment,
    )
    output_frames = read_video_frames(path, environment)
    first_source_frame = round(expected_start * float(metadata["frame_rate"]))
    for index, output_frame in enumerate(output_frames):
        expected_index = first_source_frame + index
        candidate_frames = source_frames[
            max(0, expected_index - 1) : min(len(source_frames), expected_index + 2)
        ]
        require(bool(candidate_frames), f"输出帧 {index} 超出预期源视频区间")
        pixel_error = min(
            sum(
                abs(actual - expected)
                for actual, expected in zip(output_frame, candidate)
            )
            / FRAME_BYTES
            for candidate in candidate_frames
        )
        require(
            pixel_error <= 4.0,
            f"输出帧 {index} 与预期源画面不符，平均像素差 {pixel_error:.3f}",
        )
    print(
        f"画面区间核验通过：{expected_start:.3f}–"
        f"{expected_start + expected_duration:.3f} 秒，共 {len(output_frames)} 帧。",
        flush=True,
    )


def create_source_fixture(
    work_dir: Path, environment: dict[str, str]
) -> tuple[Path, Path]:
    source = work_dir / "原始 灯塔 sample.mp4"
    subtitles = work_dir / "原始 灯塔 sample.srt"
    require(SAMPLE_GENERATOR.is_file(), f"找不到样例生成器：{SAMPLE_GENERATOR}")
    require(SAMPLE_SUBTITLES.is_file(), f"找不到样例字幕：{SAMPLE_SUBTITLES}")
    run(
        [sys.executable, str(SAMPLE_GENERATOR), "--output", str(source)],
        environment=environment,
    )
    shutil.copyfile(SAMPLE_SUBTITLES, subtitles)
    require(source.is_file() and subtitles.is_file(), "没有生成视频和字幕夹具")
    return source, subtitles


def run_dialogue_clip(
    source: Path,
    subtitles: Path,
    query: str,
    match: int | None,
    before: float,
    after: float,
    output: Path,
    subtitle_output: Path | None,
    environment: dict[str, str],
    *,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        "-m",
        "captioncut",
        "dialogue-clip",
        str(source),
        "-s",
        str(subtitles),
        query,
        "--before",
        str(before),
        "--after",
        str(after),
        "-o",
        str(output),
    ]
    if match is not None:
        command.extend(["--match", str(match)])
    if subtitle_output is not None:
        command.extend(["--subtitle-output", str(subtitle_output)])
    return run(command, environment=environment, input_text=input_text)


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        require(shutil.which(binary) is not None, f"找不到 {binary}，请安装 FFmpeg。")

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="captioncut-dialogue-clip-", dir=temporary_root
    ) as temporary:
        work_dir = Path(temporary)
        environment = make_environment(temporary_root)
        source, subtitles = create_source_fixture(work_dir, environment)
        fingerprints = {source: sha256(source), subtitles: sha256(subtitles)}
        try:
            source_metadata = probe_video(source, environment)
            source_frames = read_video_frames(source, environment)
            source_duration = float(source_metadata["duration"])
            require(abs(source_duration - 8.0) <= 0.08, "样例视频应为 8 秒")
            for label, match in (("显式选择", 2), ("交互选择", None)):
                output = work_dir / f"{label} 灯塔 second.mp4"
                subtitle_output = output.with_suffix(".srt")
                run_dialogue_clip(
                    source,
                    subtitles,
                    "灯塔",
                    match,
                    0.25,
                    0.25,
                    output,
                    subtitle_output if match is not None else None,
                    environment,
                    input_text="2\n" if match is None else None,
                )
                check_clip_video(
                    output,
                    source_metadata=source_metadata,
                    source_frames=source_frames,
                    expected_start=3.5,
                    expected_duration=2.0,
                    environment=environment,
                )
                actual_cues = read_srt_independently(subtitle_output)
                require(
                    actual_cues == [(1, 250, 1750, "沿着灯塔的光返航。")],
                    f"{label} 第二次命中的字幕时间轴或正文错误：{actual_cues!r}",
                )

            boundary_subtitles = work_dir / "边界 padding subtitles.srt"
            boundary_subtitles.write_text(
                "1\n00:00:00,200 --> 00:00:00,800\n边界开始\n\n"
                "2\n00:00:07,300 --> 00:00:07,800\n边界结束\n",
                encoding="utf-8",
                newline="\n",
            )
            fingerprints[boundary_subtitles] = sha256(boundary_subtitles)
            boundary_outputs = (
                ("边界开始", 1, 0.0, 1.8, 200, 800),
                ("边界结束", 2, 6.3, source_duration, 1000, 1500),
            )
            for label, match, start, end, cue_start, cue_end in boundary_outputs:
                boundary_video = work_dir / f"{label} clip.mp4"
                boundary_srt = work_dir / f"{label} clip.srt"
                run_dialogue_clip(
                    source,
                    boundary_subtitles,
                    "边界",
                    match,
                    1.0,
                    1.0,
                    boundary_video,
                    boundary_srt,
                    environment,
                )
                check_clip_video(
                    boundary_video,
                    source_metadata=source_metadata,
                    source_frames=source_frames,
                    expected_start=start,
                    expected_duration=end - start,
                    environment=environment,
                )
                actual_boundary_cues = read_srt_independently(boundary_srt)
                require(
                    actual_boundary_cues == [(1, cue_start, cue_end, label)],
                    f"{label} 片段没有正确裁边字幕：{actual_boundary_cues!r}",
                )

            no_match_video = work_dir / "无匹配 clip.mp4"
            no_match_srt = work_dir / "无匹配 clip.srt"
            no_match = run_dialogue_clip(
                source,
                subtitles,
                "绝不可能命中",
                1,
                0.25,
                0.25,
                no_match_video,
                no_match_srt,
                environment,
            )
            no_match_output = f"{no_match.stdout}\n{no_match.stderr}"
            require(
                not no_match_video.exists() and not no_match_srt.exists(),
                "无匹配时不应生成输出文件",
            )
            require(
                "未找到" in no_match_output and "绝不可能命中" in no_match_output,
                "无匹配命令没有明确的零命中提示",
            )
        finally:
            for source_path, fingerprint in fingerprints.items():
                require(source_path.is_file(), f"输入文件被删除：{source_path}")
                require(
                    sha256(source_path) == fingerprint,
                    f"输入文件字节改变：{source_path}",
                )

    print(
        "对白命中剪辑冒烟通过：显式及交互选择第二个“灯塔”命中，"
        "FFprobe 时长/帧率/尺寸、实际画面区间、完整解码、SRT 归零、"
        "首尾边界截断、中文无匹配行为和输入 SHA-256 均正确。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
    ) as error:
        print(f"对白命中剪辑冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
