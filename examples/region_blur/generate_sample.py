"""生成带两处静态文字和合成音轨的原创打码示例视频。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 CaptionCut 固定区域打码示例视频")
    parser.add_argument("--output", required=True, help="输出 MP4 文件路径")
    args = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        parser.error("找不到 ffmpeg，请先安装 FFmpeg 并将其加入 PATH")

    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    filters = (
        "drawbox=x=32:y=110:w=270:h=60:color=white:t=fill,"
        "drawbox=x=338:y=110:w=270:h=60:color=white:t=fill,"
        "drawtext=text='CALL 555-013-4281':fontcolor=black:fontsize=20:x=43:y=130,"
        "drawtext=text='ADDRESS 17 OAK STREET':fontcolor=black:fontsize=20:x=348:y=130,"
        "drawbox=x='40+90*sin(2*PI*t/3)':y=250:w=56:h=56:color=0xf2b84b:t=fill"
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
            "color=c=0x243447:s=640x360:r=25:d=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3",
            "-vf",
            filters,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "24",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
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
