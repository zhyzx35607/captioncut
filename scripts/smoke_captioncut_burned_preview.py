#!/usr/bin/env python3
"""用真实 CaptionCut CLI 验证示例素材的字幕预览烧录。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_VIDEO = PROJECT_ROOT / "examples" / "vertical_reframe" / "sample.mp4"
SOURCE_SUBTITLES = PROJECT_ROOT / "examples" / "vertical_reframe" / "sample.srt"
FRAME_WIDTH = 1280
FRAME_HEIGHT = 720
PREVIEW_START = 1.0
PREVIEW_DURATION = 2.8


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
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
    require(path.is_file() and path.stat().st_size > 0, f"未生成有效视频：{path}")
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
    require(
        video_streams[0].get("width") == FRAME_WIDTH
        and video_streams[0].get("height") == FRAME_HEIGHT,
        f"{path} 分辨率错误，应为 {FRAME_WIDTH}x{FRAME_HEIGHT}：{metadata}",
    )
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.2,
        f"{path} 时长错误：{duration:.3f} 秒，预期 {expected_duration:.3f} 秒",
    )
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])


def magenta_pixels(path: Path, timestamp: float) -> int:
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(path),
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
            f"无法读取 {path} 的 {timestamp:.3f} 秒画面："
            f"{result.stderr.decode(errors='replace')}"
        )

    frame = result.stdout
    expected_size = FRAME_WIDTH * FRAME_HEIGHT * 3
    require(len(frame) == expected_size, f"{path} 视频帧大小无效：{len(frame)} 字节")
    top = int(FRAME_HEIGHT * 0.70)
    bottom = int(FRAME_HEIGHT * 0.94)
    count = 0
    for row_index in range(top, bottom):
        row_start = row_index * FRAME_WIDTH * 3
        row = frame[row_start : row_start + FRAME_WIDTH * 3]
        count += sum(
            red > 170 and green < 140 and blue > 130
            for red, green, blue in zip(row[0::3], row[1::3], row[2::3], strict=True)
        )
    return count


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中。")
    captioncut = shutil.which("captioncut")
    if captioncut is None:
        raise RuntimeError(
            "找不到已安装的 captioncut 命令；请先运行 `uv sync --locked --group dev`。"
        )
    for fixture in (SOURCE_VIDEO, SOURCE_SUBTITLES):
        require(fixture.is_file(), f"找不到冒烟测试素材：{fixture}")

    video_hash = sha256(SOURCE_VIDEO)
    subtitles_hash = sha256(SOURCE_SUBTITLES)
    with tempfile.TemporaryDirectory(
        prefix="captioncut-burned-preview-", dir=os.environ.get("TMPDIR") or None
    ) as temporary:
        preview = Path(temporary) / "preview.mp4"
        preview_result = run(
            [
                captioncut,
                "preview",
                str(SOURCE_VIDEO),
                "-s",
                str(SOURCE_SUBTITLES),
                "--start",
                str(PREVIEW_START),
                "--duration",
                str(PREVIEW_DURATION),
                "--font-size",
                "44",
                "--color",
                "#FF00FF",
                "--position-x",
                "50",
                "--position-y",
                "82",
                "-o",
                str(preview),
            ]
        )
        require(
            f"预览视频已导出：{preview}" in preview_result.stdout,
            f"预览命令未确认导出 {preview}：{preview_result.stdout}",
        )
        probe_video(preview, expected_duration=PREVIEW_DURATION)

        source_visible_pixels = magenta_pixels(SOURCE_VIDEO, 2.0)
        preview_visible_pixels = magenta_pixels(preview, 2.0 - PREVIEW_START)
        require(
            preview_visible_pixels > source_visible_pixels + 80,
            "字幕有效时间内未检测到足够的洋红色字幕像素："
            f"源视频 {source_visible_pixels}，预览 {preview_visible_pixels}",
        )
        source_inactive_pixels = magenta_pixels(SOURCE_VIDEO, 3.7)
        preview_inactive_pixels = magenta_pixels(preview, 3.7 - PREVIEW_START)
        require(
            preview_inactive_pixels <= source_inactive_pixels + 20,
            "字幕结束后仍检测到额外的洋红色画面像素："
            f"源视频 {source_inactive_pixels}，预览 {preview_inactive_pixels}",
        )
        require(sha256(SOURCE_VIDEO) == video_hash, "预览命令修改了输入视频字节")
        require(sha256(SOURCE_SUBTITLES) == subtitles_hash, "预览命令修改了输入字幕字节")
        print(f"预览输出路径：{preview}")

    print("字幕预览 CLI 冒烟通过：非零起点字幕时机和时长正确、完整可解码，两个输入均未改变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
