"""生成用于验证横屏取景的原创短视频素材。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 CaptionCut 竖屏取景示例视频")
    parser.add_argument("--output", default="sample.mp4", help="输出 MP4 路径")
    args = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        parser.error("找不到 ffmpeg，请先安装 FFmpeg 并将其加入 PATH")

    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    # 亮黄色人形从 16:9 画面中部缓慢移动，彩色边缘和 9:16、1:1 边界标记
    # 可帮助观察拖动取景位置后的画面变化。
    filters = (
        "drawbox=x=0:y=0:w=28:h=720:color=0xe85d68:t=fill,"
        "drawbox=x=1252:y=0:w=28:h=720:color=0x38b6ad:t=fill,"
        "drawbox=x=437:y=0:w=5:h=720:color=0xf2b84b@0.85:t=fill,"
        "drawbox=x=838:y=0:w=5:h=720:color=0xf2b84b@0.85:t=fill,"
        "drawbox=x=280:y=0:w=3:h=720:color=white@0.50:t=fill,"
        "drawbox=x=997:y=0:w=3:h=720:color=white@0.50:t=fill,"
        "drawbox=x=638:y=0:w=4:h=720:color=white@0.28:t=fill,"
        "drawbox=x=437:y=0:w=45:h=12:color=0xf2b84b:t=fill,"
        "drawbox=x=797:y=0:w=46:h=12:color=0xf2b84b:t=fill,"
        "drawbox=x=437:y=708:w=45:h=12:color=0xf2b84b:t=fill,"
        "drawbox=x=797:y=708:w=46:h=12:color=0xf2b84b:t=fill,"
        # 由头、躯干和四肢构成的简洁人物占位图，整体水平缓慢移动。
        "drawbox=x='604+150*sin(t*0.62)':y=218:w=72:h=72:color=0xf2b84b:t=fill,"
        "drawbox=x='588+150*sin(t*0.62)':y=298:w=104:h=156:color=0xf2b84b:t=fill,"
        "drawbox=x='548+150*sin(t*0.62)':y=320:w=38:h=126:color=0xf2b84b:t=fill,"
        "drawbox=x='694+150*sin(t*0.62)':y=320:w=38:h=126:color=0xf2b84b:t=fill,"
        "drawbox=x='596+150*sin(t*0.62)':y=454:w=40:h=154:color=0xf2b84b:t=fill,"
        "drawbox=x='644+150*sin(t*0.62)':y=454:w=40:h=154:color=0xf2b84b:t=fill,"
        # 用深色面部和胸前标记加强人物轮廓辨识度。
        "drawbox=x='620+150*sin(t*0.62)':y=244:w=9:h=9:color=0x283a54:t=fill,"
        "drawbox=x='651+150*sin(t*0.62)':y=244:w=9:h=9:color=0x283a54:t=fill,"
        "drawbox=x='626+150*sin(t*0.62)':y=332:w=28:h=8:color=0x283a54:t=fill"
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
            "25",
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
