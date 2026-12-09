"""生成含左右色块标记和音轨的原创横屏裁切示例。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 CaptionCut 横屏裁切示例视频")
    parser.add_argument("--output", required=True, help="输出 MP4 文件路径")
    args = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        parser.error("找不到 ffmpeg，请先安装 FFmpeg 并将其加入 PATH")

    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    subtitles = Path(__file__).with_name("sample.srt")
    filters = (
        "drawbox=x=0:y=0:w=200:h=720:color=0xe85d68:t=fill,"
        "drawbox=x=195:y=0:w=12:h=720:color=white:t=fill,"
        "drawbox=x=1073:y=0:w=12:h=720:color=white:t=fill,"
        "drawbox=x=1080:y=0:w=200:h=720:color=0x38b6ad:t=fill,"
        "drawbox=x='525+55*sin(t)':y=245:w=230:h=230:color=0xf2b84b:t=fill,"
        "drawbox=x='610-45*cos(t*0.8)':y=300:w=65:h=120:color=0x283a54:t=fill"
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
            "color=c=0x14273b:s=1280x720:r=25:d=8",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=8",
            "-i",
            str(subtitles),
            "-vf",
            filters,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map",
            "2:s:0",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-c:s",
            "mov_text",
            "-metadata:s:s:0",
            "language=zho",
            "-metadata:s:s:0",
            "title=中文字幕",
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
