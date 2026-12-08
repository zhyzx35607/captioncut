"""CaptionCut 的简体中文命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .pipeline import (
    PipelineError,
    export_video,
    read_srt,
    transcribe_video,
)


def _add_recognition_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model", default="base", help="本地 Whisper 模型名称或路径，默认 base")
    parser.add_argument("--device", choices=("cpu", "cuda", "auto"), default="cpu", help="推理设备，默认 CPU")
    parser.add_argument("--language", help="语言代码，例如 zh")
    parser.add_argument("--compute-type", help="faster-whisper 计算精度，例如 int8 或 float16")


def _run_transcribe(args: argparse.Namespace) -> int:
    output = transcribe_video(
        args.video,
        args.output,
        model=args.model,
        language=args.language,
        device=args.device,
        compute_type=args.compute_type,
    )
    print(f"字幕已生成：{output}")
    return 0


def _run_export(args: argparse.Namespace) -> int:
    output = export_video(
        args.video,
        args.subtitles,
        args.output,
        start=args.start,
        end=args.end,
        burn_subtitles=not args.no_burn,
    )
    print(f"成片已导出：{output}")
    return 0


def _run_smoke(args: argparse.Namespace) -> int:
    fixture = Path(args.fixture).expanduser()
    output_dir = Path(args.output).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    subtitle = output_dir / "captions.srt"
    movie = output_dir / "captioned.mp4"

    transcribe_video(
        fixture,
        subtitle,
        model=args.model,
        language=args.language,
        device=args.device,
        compute_type=args.compute_type,
        allow_placeholder=True,
    )
    used_test_caption = any(cue.text == "（请编辑此处字幕）" for cue in read_srt(subtitle))
    if used_test_caption:
        print("未能使用本地识别模型，冒烟测试将使用明确标记的待编辑字幕。")

    export_video(fixture, subtitle, movie, start=args.start, end=args.end, burn_subtitles=True)
    report = {
        "input": str(fixture),
        "subtitles": str(subtitle),
        "output": str(movie),
        "recognition": "test-caption" if used_test_caption else "local-model",
        "status": "ok",
    }
    (output_dir / "smoke.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"冒烟验证完成：{movie}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="captioncut", description="本地视频字幕、片段剪辑与 GIF 导出工具")
    commands = parser.add_subparsers(dest="command", required=True)

    transcribe = commands.add_parser("transcribe", help="导入视频并生成带时间戳的 SRT 字幕")
    transcribe.add_argument("video", help="输入视频文件")
    transcribe.add_argument("-o", "--output", required=True, help="输出 SRT 文件")
    _add_recognition_options(transcribe)
    transcribe.set_defaults(run=_run_transcribe)

    export = commands.add_parser("export", help="按时间范围裁剪视频并烧录字幕")
    export.add_argument("video", help="输入视频文件")
    export.add_argument("-s", "--subtitles", required=True, help="SRT 字幕文件")
    export.add_argument("-o", "--output", required=True, help="输出视频文件")
    export.add_argument("--start", type=float, help="裁剪起点，单位为秒")
    export.add_argument("--end", type=float, help="裁剪终点，单位为秒")
    export.add_argument("--no-burn", action="store_true", help="仅裁剪，不烧录字幕")
    export.set_defaults(run=_run_export)

    smoke = commands.add_parser("smoke", help="实跑视频输入、字幕生成与成片导出")
    smoke.add_argument("--fixture", required=True, help="真实媒体样例路径")
    smoke.add_argument("--output", required=True, help="验证产物目录")
    smoke.add_argument("--start", type=float, help="可选裁剪起点，单位为秒")
    smoke.add_argument("--end", type=float, help="可选裁剪终点，单位为秒")
    _add_recognition_options(smoke)
    smoke.set_defaults(run=_run_smoke)

    web = commands.add_parser("web", help="启动本地视频工作台")
    web.add_argument("--host", default="127.0.0.1", help="监听地址")
    web.add_argument("--port", type=int, default=8765, help="监听端口")
    web.add_argument("--workspace", help="允许编辑的本地目录")
    web.set_defaults(run=_run_web)
    return parser


def _run_web(args: argparse.Namespace) -> int:
    from .web import serve

    serve(host=args.host, port=args.port, workspace=args.workspace)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (PipelineError, OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
