#!/usr/bin/env python3
"""用真实 CaptionCut CLI 验证字幕烧录、视频解码及输入保护。"""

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
    require(video_streams[0].get("width", 0) == FRAME_WIDTH, f"视频宽度错误：{metadata}")
    require(video_streams[0].get("height", 0) == FRAME_HEIGHT, f"视频高度错误：{metadata}")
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
        red > 180 and green > 180 and blue > 180
        for red, green, blue in zip(
            result.stdout[0::3], result.stdout[1::3], result.stdout[2::3], strict=True
        )
    )


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中。")

    captioncut = [sys.executable, "-m", "captioncut"]
    with tempfile.TemporaryDirectory(prefix="captioncut-burn-smoke-") as temporary:
        work_dir = Path(temporary)
        source = work_dir / "source.mp4"
        subtitles = work_dir / "captions.srt"
        rendered = work_dir / "burned.mp4"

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
            "1\n00:00:00,500 --> 00:00:03,500\nCAPTION BURN CHECK\n",
            encoding="utf-8",
        )
        source_hash = sha256(source)
        subtitle_hash = sha256(subtitles)

        render_result = run(
            [
                *captioncut,
                "burn",
                str(source),
                "-s",
                str(subtitles),
                "--style-preset",
                "classic",
                "--position-x",
                "50",
                "--position-y",
                "50",
                "-o",
                str(rendered),
            ]
        )
        require(
            f"字幕已烧录，视频已导出：{rendered}" in render_result.stdout,
            f"烧录命令未确认导出：{render_result.stdout}",
        )
        probe_video(rendered, expected_duration=4)
        require(
            bright_pixel_count(source, 2) < 10,
            "生成的源视频意外包含亮色画面，无法确认字幕可见",
        )
        require(
            bright_pixel_count(rendered, 2) > 20,
            "烧录视频抽样帧中未检测到预期的白色字幕",
        )
        require(sha256(source) == source_hash, "字幕烧录修改了源视频字节")
        require(sha256(subtitles) == subtitle_hash, "字幕烧录修改了源字幕字节")

    print("字幕烧录冒烟通过：输出可完整解码、抽样画面可见字幕，源视频与字幕字节未改变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
