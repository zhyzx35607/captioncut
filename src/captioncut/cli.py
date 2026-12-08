"""CaptionCut 的简体中文命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .subtitles import clip_cues, read_srt, shift_cues, write_srt
from .video import export_video


def _render(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser()
    srt_output = Path(args.srt_output).expanduser() if args.srt_output else None

    clipped = None
    if srt_output is not None:
        cues = shift_cues(read_srt(subtitles), args.offset)
        clipped = clip_cues(cues, args.start or 0, args.end)
    if srt_output is not None:
        protected_files = {video.resolve(), subtitles.resolve(), output.resolve()}
        if srt_output.resolve() in protected_files:
            raise ValueError("SRT 输出路径不能覆盖输入视频、输入字幕或视频成片。")
    if output.resolve() == subtitles.resolve():
        raise ValueError("视频输出路径不能覆盖输入字幕文件。")

    export_video(
        video,
        subtitles,
        output,
        start=args.start,
        end=args.end,
        font_size=args.font_size,
        position=args.position,
        subtitle_offset=args.offset,
    )

    if srt_output is not None and clipped is not None:
        write_srt(clipped, srt_output)

    print(f"视频已导出：{output}")
    if srt_output is not None:
        print(f"裁剪字幕已导出：{srt_output}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    from .web import serve

    serve(host=args.host, port=args.port, workspace=args.workspace)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captioncut",
        description="在本机编辑 SRT 字幕、预览视频并导出字幕成片。",
        epilog="示例：captioncut serve；captioncut render video.mp4 -s captions.srt -o output.mp4 --srt-output output.srt",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="启动本地字幕编辑工作台")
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
    render.add_argument("--font-size", type=int, default=32, help="字幕字号，默认 32")
    render.add_argument(
        "--position",
        choices=("bottom", "center", "top"),
        default="bottom",
        help="字幕位置，默认 bottom",
    )
    render.set_defaults(run=_render)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
