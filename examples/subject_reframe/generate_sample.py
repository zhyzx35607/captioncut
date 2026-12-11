#!/usr/bin/env python3
"""生成用于自动主体跟随验证的原创横屏短片。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def generate(output: Path) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise SystemExit("请先安装 FFmpeg，并确保 ffmpeg 命令可用。")

    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x202020:s=640x360:r=24:d=1.5",
            "-f",
            "lavfi",
            "-i",
            "color=c=lime:s=60x150:r=24:d=1.5",
            "-filter_complex",
            "[0:v][1:v]overlay=x=40+240*t:y=105:eval=frame[video]",
            "-map",
            "[video]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="生成自动主体跟随用横屏短片")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).with_name("sample.mp4"),
        help="输出视频路径（默认写入本目录的 sample.mp4）",
    )
    args = parser.parse_args()
    print(f"已生成原创移动主体样片：{generate(args.output)}")


if __name__ == "__main__":
    main()
