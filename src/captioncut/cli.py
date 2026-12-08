"""CaptionCut 的简体中文命令行入口。"""

from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

from .subtitles import clip_cues, read_srt, shift_cues, write_srt
from .video import VideoError, render_video


def _position(value: str) -> int:
    named_positions = {"top": 92, "center": 50, "bottom": 8, "顶部": 92, "居中": 50, "底部": 8}
    if value.lower() in named_positions:
        return named_positions[value.lower()]
    try:
        position = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("位置请填写 top、center、bottom 或距底边 0 到 100 的百分比") from error
    if not 0 <= position <= 100:
        raise argparse.ArgumentTypeError("字幕距底边的位置必须在 0 到 100 之间")
    return position


def _same_file(first: Path, second: Path) -> bool:
    try:
        return first.resolve() == second.resolve() or (
            first.exists() and second.exists() and os.path.samefile(first, second)
        )
    except OSError:
        return first.resolve() == second.resolve()


def _run_render(args: argparse.Namespace) -> int:
    source_srt = Path(args.subtitles).expanduser()
    cues = shift_cues(read_srt(source_srt), args.offset)
    output = Path(args.output).expanduser()
    if args.srt_output:
        srt_output = Path(args.srt_output).expanduser()
        if _same_file(source_srt, srt_output):
            raise ValueError("新 SRT 的输出路径不能覆盖输入字幕文件。")
        write_srt(clip_cues(cues, args.start or 0, args.end), srt_output)

    render_video(
        args.video,
        cues,
        output,
        start=args.start,
        end=args.end,
        font_size=args.font_size,
        position=args.position,
        burn_subtitles=not args.no_burn,
    )
    print(f"成片已导出：{output}")
    if args.srt_output:
        print(f"裁剪字幕已导出：{args.srt_output}")
    return 0


def _run_serve(args: argparse.Namespace) -> int:
    from .web import serve

    serve(host=args.host, port=args.port, workspace=args.workspace)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="captioncut", description="本地视频字幕剪辑与烧录工具")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="启动本地字幕剪辑网页")
    serve.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机访问")
    serve.add_argument("--port", type=int, default=8765, help="网页端口，默认 8765")
    serve.add_argument("--workspace", help="保存导入文件和导出结果的工作目录")
    serve.set_defaults(run=_run_serve)

    render = commands.add_parser("render", help="裁剪视频并导出中文字幕成片")
    render.add_argument("video", help="输入视频文件")
    render.add_argument("-s", "--subtitles", required=True, help="输入 SRT 字幕文件")
    render.add_argument("-o", "--output", required=True, help="输出 MP4 文件")
    render.add_argument("--srt-output", help="可选，输出经过偏移和裁剪换算的新 SRT 文件")
    render.add_argument("--start", type=float, help="裁剪起点，单位为秒")
    render.add_argument("--end", type=float, help="裁剪终点，单位为秒")
    render.add_argument("--offset", type=float, default=0, help="字幕整体偏移秒数，正数延后，负数提前")
    render.add_argument("--font-size", type=int, default=40, help="字幕字号，默认 40")
    render.add_argument("--position", type=_position, default=8, metavar="位置", help="字幕距底边的位置：top、center、bottom 或 0–100 百分比，默认 8")
    render.add_argument("--no-burn", action="store_true", help="仅裁剪视频，不将字幕烧录到画面")
    render.set_defaults(run=_run_render)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "render":
            if not math.isfinite(args.offset):
                raise ValueError("字幕偏移必须是有限数值。")
            if args.start is not None and not math.isfinite(args.start):
                raise ValueError("裁剪起点必须是有限数值。")
            if args.end is not None and not math.isfinite(args.end):
                raise ValueError("裁剪终点必须是有限数值。")
        return int(args.run(args))
    except (VideoError, OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
