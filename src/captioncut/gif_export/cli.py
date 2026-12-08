"""GIF 导出的简体中文命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .exporter import GIFExportError, export_gif


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m captioncut.gif_export",
        description="从本地视频截取片段并导出为 GIF，不修改原视频。",
    )
    parser.add_argument("video", help="本地输入视频文件")
    parser.add_argument("-o", "--output", required=True, help="GIF 输出文件路径")
    parser.add_argument("--start", type=float, default=0, help="片段起始时间，单位为秒，默认 0")
    parser.add_argument("--end", type=float, required=True, help="片段结束时间，单位为秒")
    parser.add_argument("--width", type=int, default=480, help="GIF 输出宽度，单位为像素，默认 480")
    parser.add_argument("--fps", type=float, default=12, help="GIF 帧率，单位为帧/秒，默认 12")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        output = export_gif(
            args.video,
            args.output,
            start=args.start,
            end=args.end,
            width=args.width,
            fps=args.fps,
        )
    except (GIFExportError, OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1

    size = output.stat().st_size
    print(f"GIF 已导出：{output.resolve()}")
    print(f"文件体积：{size:,} 字节（{size / 1024:.1f} KiB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
