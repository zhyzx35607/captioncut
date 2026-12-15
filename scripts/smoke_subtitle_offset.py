#!/usr/bin/env python3
"""用真实 FFmpeg CLI 验证字幕偏移预览与成片导出。"""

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
            f"无法读取 {timestamp:.3f} 秒的预览帧：{result.stderr.decode(errors='replace')}"
        )
    require(len(result.stdout) == 320 * 180 * 3, f"预览帧大小无效：{len(result.stdout)} 字节")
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
    help_result = run([*captioncut, "preview", "--help"])
    require(
        "--offset" in help_result.stdout,
        "captioncut preview 尚未提供 --offset；预期用法：preview VIDEO -s SRT --offset SECONDS -o OUTPUT",
    )

    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-offset-") as temporary:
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
                "color=c=0x263746:s=320x180:r=24:d=4",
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
            "1\n00:00:01,000 --> 00:00:01,500\nOFFSET CHECK\n",
            encoding="utf-8",
        )
        source_hash = sha256(source)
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
            "预览字幕在偏移前仍可见，偏移预览没有正确延后字幕",
        )
        require(
            bright_pixel_count(preview, 1.9) > 20,
            "预览字幕在偏移后不可见，偏移预览没有正确显示字幕",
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
                "-o",
                str(rendered),
            ]
        )
        require(
            f"视频已导出：{rendered}" in render_result.stdout,
            f"成片命令未确认导出：{render_result.stdout}",
        )
        require(
            f"字幕文件已导出：{corrected_srt}" in render_result.stdout,
            f"SRT 命令未确认导出：{render_result.stdout}",
        )
        corrected = corrected_srt.read_text(encoding="utf-8")
        require(
            "00:00:01,750 --> 00:00:02,250\nOFFSET CHECK" in corrected,
            f"导出的 SRT 未按 {offset} 秒偏移：{corrected}",
        )
        probe_video(rendered, expected_duration=4)
        require(sha256(source) == source_hash, "偏移预览或成片导出修改了输入视频")

    print("字幕偏移 CLI 冒烟通过：预览时间、校正 SRT 与成片均符合预期。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
