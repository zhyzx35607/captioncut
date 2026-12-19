#!/usr/bin/env python3
"""用本机 FFmpeg 和正式 CLI 冒烟验证字幕导出，不访问外部模型服务。"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VIDEO_WIDTH = 320
VIDEO_HEIGHT = 180
VIDEO_DURATION = 3.0
INPUT_SRT = (
    "1\n00:00:00,250 --> 00:00:01,000\nCI RECOVERY CAPTION\n\n"
    "2\n00:00:01,250 --> 00:00:02,000\nSECOND SMOKE LINE\n"
)
EXPECTED_SRT = (
    "1\n00:00:00,500 --> 00:00:01,250\nCI RECOVERY CAPTION\n\n"
    "2\n00:00:01,500 --> 00:00:02,250\nSECOND SMOKE LINE\n"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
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
    if result.stdout.strip():
        print(result.stdout.rstrip())
    if result.stderr.strip():
        print(result.stderr.rstrip(), file=sys.stderr)
    if not result.stdout.strip() and not result.stderr.strip():
        print("(无 stdout/stderr)")
    print(f"退出码：{result.returncode}")
    if result.returncode != 0:
        raise RuntimeError(f"命令执行失败：{shlex.join(command)}")
    return result


def make_environment(temporary: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["TMPDIR"] = str(temporary)
    return environment


def main() -> int:
    captioncut = shutil.which("captioncut")
    if captioncut is None:
        raise RuntimeError(
            "找不到已安装的 captioncut 命令；请先安装 CaptionCut 并激活其虚拟环境。"
        )

    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中。")

    with tempfile.TemporaryDirectory(prefix="captioncut-ci-recovery-") as temporary:
        work_dir = Path(temporary)
        environment = make_environment(work_dir)
        source_video = work_dir / "source.mp4"
        source_srt = work_dir / "source.srt"
        output_video = work_dir / "rendered.mp4"
        output_srt = work_dir / "exported.srt"
        print(f"临时工作目录：{work_dir}")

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
                f"color=c=0x263746:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:r=24:d={VIDEO_DURATION:g}",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(source_video),
            ],
            environment,
        )
        require(source_video.is_file() and source_video.stat().st_size > 0, "FFmpeg 未生成有效样片。")
        source_srt.write_text(INPUT_SRT, encoding="utf-8")

        render_result = run(
            [
                captioncut,
                "render",
                str(source_video),
                "--subtitles",
                str(source_srt),
                "--output",
                str(output_video),
                "--subtitle-output",
                str(output_srt),
                "--offset",
                "0.25",
            ],
            environment,
        )
        require(f"视频已导出：{output_video}" in render_result.stdout, "CLI 未确认视频导出成功。")
        require(f"字幕文件已导出：{output_srt}" in render_result.stdout, "CLI 未确认字幕导出成功。")
        require(output_srt.is_file(), f"CLI 未生成 SRT 文件：{output_srt}")
        actual_srt = output_srt.read_text(encoding="utf-8")
        require(
            actual_srt == EXPECTED_SRT,
            f"导出的 SRT 正文或时间戳不符合预期。\n预期：\n{EXPECTED_SRT}\n实际：\n{actual_srt}",
        )
        print("正式 CLI 导出的 SRT：")
        print(actual_srt, end="" if actual_srt.endswith("\n") else "\n")
        print("SRT 验证通过：两条字幕正文正确，时间戳已按 0.25 秒偏移。")

        probe_result = run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,width,height:format=duration",
                "-of",
                "json",
                str(output_video),
            ],
            environment,
        )
        metadata = json.loads(probe_result.stdout)
        video_streams = [
            stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"
        ]
        require(len(video_streams) == 1, f"成片应包含一个视频流：{metadata}")
        video_stream = video_streams[0]
        require(
            (video_stream.get("width"), video_stream.get("height")) == (VIDEO_WIDTH, VIDEO_HEIGHT),
            f"成片画幅错误：{video_stream}",
        )
        duration = float(metadata["format"]["duration"])
        require(
            abs(duration - VIDEO_DURATION) < 0.2,
            f"成片时长错误：{duration:.3f} 秒，预期 {VIDEO_DURATION:.3f} 秒",
        )
        print(f"ffprobe 验证通过：{VIDEO_WIDTH}×{VIDEO_HEIGHT}，{duration:.3f} 秒，含视频流。")

        run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(output_video), "-f", "null", "-"],
            environment,
        )
        print("完整视频解码通过；冒烟完成，无外部模型服务调用。")

    print("临时文件已清理。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.SubprocessError, OSError, KeyError, ValueError) as error:
        print(f"CaptionCut CI recovery 冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
