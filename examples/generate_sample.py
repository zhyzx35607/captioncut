"""用 FFmpeg 生成无外部素材的原创几何动画示例视频。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 CaptionCut 中文字幕示例短片")
    parser.add_argument("--output", required=True, help="输出 MP4 文件路径")
    args = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        parser.error("找不到 ffmpeg，请先安装 FFmpeg 并将其加入 PATH")

    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    filters = (
        "drawbox=x='70+35*sin(t*0.9)':y=105:w=210:h=210:color=0xf0b54a:t=fill,"
        "drawbox=x='510-50*cos(t*0.8)':y=285:w=270:h=110:color=0x36a184:t=fill,"
        "drawbox=x='390+25*sin(t*1.3)':y=365:w=70:h=70:color=0xd76555:t=fill"
    )
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x14273b:s=960x540:r=25:d=8",
            "-vf",
            filters,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )
    print(f"已生成示例视频：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
