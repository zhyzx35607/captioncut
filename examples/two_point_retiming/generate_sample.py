"""生成双点字幕校准示例所需的原创短片和漂移字幕。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


SUBTITLES = """1
00:00:00,500 --> 00:00:01,500
夜航者离开蓝色星港。

2
00:00:02,000 --> 00:00:03,000
远处的金色信标开始闪烁。

3
00:00:05,000 --> 00:00:06,000
飞船穿过一片安静的星云。

4
00:00:07,000 --> 00:00:08,000
航线尽头出现新的光点。

5
00:00:10,000 --> 00:00:11,000
引擎声渐渐融进宇宙的寂静。

6
00:00:12,000 --> 00:00:13,000
旅程在晨光抵达前继续。

7
00:00:16,000 --> 00:00:17,000
星港已经成为身后的微光。
"""


def generate_video(output: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("找不到 ffmpeg，请先安装 FFmpeg 并将其加入 PATH")

    filters = (
        "drawgrid=width=80:height=60:thickness=1:color=0x28415c@0.42,"
        "drawbox=x='mod(76+42*t,560)':y='145+54*sin(t*0.65)':w=30:h=30:color=0xf0b54a:t=fill,"
        "drawbox=x='mod(530-31*t,620)':y='62+38*cos(t*0.8)':w=9:h=9:color=0x67d5cf:t=fill,"
        "drawbox=x='mod(220+24*t,620)':y='250+27*sin(t*0.48)':w=5:h=5:color=0xd76555:t=fill,"
        "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
        "text='A QUIET ORBIT':x=32:y=28:fontsize=22:fontcolor=0xeaf0f4,"
        "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
        "text='ORIGINAL SHORT FILM  /  22 SEC':x=34:y=58:fontsize=11:fontcolor=0x91a9bd"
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
            "color=c=0x101d31:s=640x360:r=24:d=22",
            "-vf",
            filters,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "27",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成原创短片和人为漂移的 SRT 字幕")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).parent, help="输出目录")
    args = parser.parse_args()
    output_dir = args.output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    video_path = output_dir / "原创夜航短片.mp4"
    subtitle_path = output_dir / "人为漂移字幕.srt"
    generate_video(video_path)
    subtitle_path.write_text(SUBTITLES, encoding="utf-8")
    print(f"已生成短片：{video_path}")
    print(f"已生成漂移字幕：{subtitle_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
