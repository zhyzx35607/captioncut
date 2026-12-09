"""CaptionCut 的简体中文命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .subtitles import clip_cues, read_srt, shift_cues, write_srt
from .aspect_crop import export_crop
from .video.render import VideoError, render_video


def _position(value: str) -> int | str:
    if value in {"bottom", "center", "top"}:
        return value
    try:
        percent = int(value)
    except ValueError as error:
        message = "位置请填写 0 到 100 的百分比，或 bottom、center、top"
        raise argparse.ArgumentTypeError(message) from error
    if not 0 <= percent <= 100:
        raise argparse.ArgumentTypeError("字幕位置百分比必须在 0 到 100 之间")
    return percent


def _crop_position(value: str) -> int:
    try:
        percent = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("取景位置请填写 0 到 100 的整数百分比") from error
    if not 0 <= percent <= 100:
        raise argparse.ArgumentTypeError("取景位置百分比必须在 0 到 100 之间")
    return percent


def _render(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser()
    srt_output = Path(args.srt_output).expanduser() if args.srt_output else None

    cues = shift_cues(read_srt(subtitles), args.offset)
    clipped = clip_cues(cues, 0 if args.start is None else args.start, args.end)
    if srt_output is not None:
        protected_files = {video.resolve(), subtitles.resolve(), output.resolve()}
        if srt_output.resolve() in protected_files:
            raise ValueError("SRT 输出路径不能覆盖输入视频、输入字幕或视频成片。")
    if output.resolve() in {video.resolve(), subtitles.resolve()}:
        raise ValueError("视频输出路径不能覆盖输入视频或输入字幕文件。")

    render_video(
        video,
        cues,
        output,
        start=args.start,
        end=args.end,
        font_size=args.font_size,
        position=args.position,
        burn_subtitles=True,
    )

    if srt_output is not None:
        write_srt(clipped, srt_output)

    print(f"视频已导出：{output}")
    if srt_output is not None:
        print(f"裁剪字幕已导出：{srt_output}")
    return 0


def _crop(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    output = Path(args.output).expanduser()
    subtitles_path = Path(args.subtitles).expanduser() if args.subtitles else None
    if output.resolve() == video.resolve():
        raise ValueError("视频输出路径不能覆盖输入视频文件。")
    if subtitles_path is not None and output.resolve() == subtitles_path.resolve():
        raise ValueError("视频输出路径不能覆盖输入字幕文件。")

    cues = []
    if subtitles_path is not None:
        cues = shift_cues(read_srt(subtitles_path), args.offset)

    export_crop(
        video,
        output,
        args.aspect_ratio,
        horizontal=args.horizontal,
        vertical=args.vertical,
        subtitles=cues,
        start=args.start,
        end=args.end,
        font_size=args.font_size,
        position=args.position,
        burn_subtitles=subtitles_path is not None,
    )
    print(f"视频已按 {args.aspect_ratio} 导出：{output}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    from .web import serve

    serve(host=args.host, port=args.port, workspace=args.workspace)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captioncut",
        description="在本机裁剪视频画幅、编辑 SRT 字幕，并导出视频片段 GIF。",
        epilog="示例：captioncut serve；captioncut render video.mp4 -s captions.srt -o output.mp4；captioncut crop video.mp4 --ratio 9:16 -o vertical.mp4",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="启动本地视频与字幕工作台（含 GIF 导出）")
    serve.add_argument("--host", default="127.0.0.1", help="网页监听地址，默认 127.0.0.1")
    serve.add_argument("--port", type=int, default=8765, help="网页监听端口，默认 8765")
    serve.add_argument("--workspace", help="项目文件目录，默认当前目录下的 .captioncut")
    serve.set_defaults(run=_serve)

    render = commands.add_parser("render", help="按片段范围裁剪视频并烧录字幕")
    render.add_argument("video", help="输入视频文件")
    render.add_argument("-s", "--subtitles", required=True, help="输入 SRT 字幕文件")
    render.add_argument("-o", "--output", required=True, help="输出视频文件")
    render.add_argument("--srt-output", help="可选，输出裁剪并换算时间后的 SRT 文件")
    render.add_argument("--start", type=float, help="裁剪起点，单位为秒，默认从头开始")
    render.add_argument("--end", type=float, help="裁剪终点，单位为秒，默认直到结尾")
    render.add_argument("--offset", type=float, default=0, help="整体字幕偏移秒数，正数延后，负数提前")
    render.add_argument("--font-size", type=int, default=40, help="字幕字号，默认 40")
    render.add_argument(
        "--position",
        type=_position,
        default=8,
        help="字幕位置：距画面底边百分比（0–100）或 bottom、center、top，默认 8",
    )
    render.set_defaults(run=_render)

    crop = commands.add_parser("crop", help="调整横竖取景并导出视频，可按新画幅烧录字幕")
    crop.add_argument("video", help="输入视频文件")
    crop.add_argument("-o", "--output", required=True, help="输出视频文件")
    crop.add_argument(
        "--ratio",
        dest="aspect_ratio",
        required=True,
        choices=("9:16", "1:1", "16:9"),
        help="导出画幅比例：9:16、1:1 或 16:9",
    )
    crop.add_argument("--horizontal", type=_crop_position, default=50, help="水平取景位置百分比，0 为最左，100 为最右，默认 50")
    crop.add_argument("--vertical", type=_crop_position, default=50, help="垂直取景位置百分比，0 为最上，100 为最下，默认 50")
    crop.add_argument("-s", "--subtitles", help="可选，输入 SRT 字幕并烧录到最终画幅")
    crop.add_argument("--start", type=float, help="可选，裁剪起点，单位为秒")
    crop.add_argument("--end", type=float, help="可选，裁剪终点，单位为秒")
    crop.add_argument("--offset", type=float, default=0, help="字幕整体偏移秒数，正数延后，负数提前，默认 0")
    crop.add_argument("--font-size", type=int, default=40, help="字幕字号，默认 40")
    crop.add_argument(
        "--position",
        type=_position,
        default=8,
        help="字幕位置：距画面底边百分比（0–100）或 bottom、center、top，默认 8",
    )
    crop.set_defaults(run=_crop)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (OSError, ValueError, VideoError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
