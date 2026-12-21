"""生成用于台词搜索示例的原创几何动画视频。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 CaptionCut 台词搜索示例视频")
    parser.add_argument("--output", required=True, help="输出 MP4 文件路径")
    args = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        parser.error("找不到 ffmpeg，请先安装 FFmpeg 并将其加入 PATH")

    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    video_filter = (
        "[0:v]drawbox=x=55:y=70:w=190:h=190:color=0xf0b54a:t=fill[v0];"
        "[1:v]drawbox=x=360:y=90:w=210:h=150:color=0x43b38a:t=fill[v1];"
        "[2:v]drawbox=x=190:y=105:w=250:h=170:color=0xd76555:t=fill[v2];"
        "[3:v]drawbox=x=420:y=55:w=145:h=245:color=0x8d6bc4:t=fill[v3];"
        "[v0][v1][v2][v3]concat=n=4:v=1:a=0[v];"
        "[4:a][5:a][6:a][7:a]concat=n=4:v=0:a=1[a]"
    )
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x14273b:s=640x360:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x362c5f:s=640x360:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x562b3d:s=640x360:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x243e4a:s=640x360:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=550:sample_rate=48000:duration=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=660:sample_rate=48000:duration=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=770:sample_rate=48000:duration=2",
        "-filter_complex",
        video_filter,
        "-map",
        "[v]",
        "-map",
        "[a]",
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
        "96k",
        "-movflags",
        "+faststart",
        str(output),
    ]
    subprocess.run(command, check=True)
    print(f"已生成示例视频：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
