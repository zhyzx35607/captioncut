"""CaptionCut 的简体中文命令行入口。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from .aspect_crop import export_crop
from .audio_export import AudioExportError, audio_duration, export_audio
from .subtitle_chapters import (
    Segment,
    clip_segment_cues,
    normalize_segments,
    sort_segments,
    segments_from_chapters,
    segments_from_points,
)
from .subtitles import clip_cues, read_srt, shift_cues, write_srt
from .vertical_reframe import export_reframe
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

    legacy_ratio = args.aspect_ratio in {"4:5", "3:4", "16:9"}
    if legacy_ratio and args.mode == "blur":
        raise ValueError("4:5、3:4 和 16:9 仅支持裁切；模糊背景请选择 9:16、1:1 或 original。")
    exporter = export_crop if legacy_ratio else export_reframe
    mode_options = {} if legacy_ratio else {"mode": args.mode}
    exporter(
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
        **mode_options,
    )
    mode_name = "完整画面加模糊背景" if args.mode == "blur" else "固定位置裁切"
    print(f"视频已按 {args.aspect_ratio} 画幅以{mode_name}方式导出：{output}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    from .web import serve

    serve(host=args.host, port=args.port, workspace=args.workspace)
    return 0


def _audio_export(args: argparse.Namespace) -> int:
    paths = [Path(value).expanduser() for value in args.inputs]
    video_suffixes = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".wmv", ".flv", ".ts", ".3gp", ".ogv"}
    inputs = []
    for source in paths:
        if source.is_dir():
            inputs.extend(sorted(
                (item for item in source.iterdir() if item.is_file() and item.suffix.lower() in video_suffixes),
                key=lambda item: item.name.lower(),
            ))
        else:
            inputs.append(source)
    if not inputs:
        raise ValueError("输入目录中没有支持的视频文件。")
    output = Path(args.output).expanduser()
    directory_output = args.output.endswith(os.sep) or (os.altsep is not None and args.output.endswith(os.altsep))
    batch = len(inputs) > 1 or any(path.is_dir() for path in paths) or output.is_dir() or directory_output

    if batch:
        audio_format = args.format or "mp3"
        extension = {"wav": ".wav", "mp3": ".mp3", "aac": ".m4a"}[audio_format]
        targets = [output / f"{source.stem}{extension}" for source in inputs]
    else:
        target = output
        if args.format:
            audio_format = args.format
            expected = {"wav": {".wav"}, "mp3": {".mp3"}, "aac": {".aac", ".m4a"}}[audio_format]
            if target.suffix.lower() not in expected:
                target = target.with_suffix(".m4a" if audio_format == "aac" else f".{audio_format}")
        else:
            suffix = target.suffix.lower()
            audio_format = {".wav": "wav", ".mp3": "mp3", ".aac": "aac", ".m4a": "aac"}.get(suffix, "mp3")
            if not suffix:
                target = target.with_suffix(".mp3")
            elif suffix not in {".wav", ".mp3", ".aac", ".m4a"}:
                raise ValueError("音频格式请选择 wav、mp3 或 aac，或使用对应的输出扩展名。")
        targets = [target]

    resolved_inputs = {source.resolve() for source in inputs}
    resolved_targets = [target.resolve() for target in targets]
    if len(set(resolved_targets)) != len(resolved_targets):
        raise ValueError("批量输入中存在同名文件，请将文件分开处理以避免输出覆盖。")
    if any(target in resolved_inputs for target in resolved_targets):
        raise ValueError("音频输出路径不能覆盖任一输入视频文件。")

    for source, target in zip(inputs, targets):
        duration = audio_duration(source)
        print(f"正在导出：{source}（音轨时长 {duration:.2f} 秒，目标格式 {audio_format.upper()}）")
        export_audio(source, target, format=audio_format)
        print(f"音轨已导出：{target}")
    return 0


def _segment_filename(title: str) -> str:
    name = re.sub(r"[^\w.-]+", "_", title, flags=re.UNICODE).strip("._")
    name = name.encode("utf-8")[:180].decode("utf-8", errors="ignore").strip("._")
    return name or "片段"


def _chapters(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output_dir = Path(args.output).expanduser()
    duration = args.duration
    if duration is None:
        from .video.render import ffprobe_duration

        duration = ffprobe_duration(video)
    cues = read_srt(subtitles)
    if args.segments is not None:
        if args.chapter_pattern:
            raise ValueError("--chapter-pattern 仅适用于 --chapters。")
        segment_data = json.loads(Path(args.segments).expanduser().read_text(encoding="utf-8"))
        segments = normalize_segments(segment_data, duration)
    elif args.points is not None:
        segments = segments_from_points(cues, duration, args.points)
    else:
        segments = segments_from_chapters(cues, duration, pattern=args.chapter_pattern)
    segments = sort_segments(segments)

    if not segments:
        raise ValueError("没有生成片段，请检查字幕章节标题或指定时间点。")
    plan_output = Path(args.plan_output).expanduser() if args.plan_output else None
    if plan_output is not None and plan_output.resolve() in {video.resolve(), subtitles.resolve()}:
        raise ValueError("片段计划文件不能覆盖输入视频或输入字幕。")
    if args.dry_run:
        print(f"共 {len(segments)} 个片段，输出目录：{output_dir}")
    elif not output_dir.exists():
        output_dir.mkdir(parents=True)
    elif not output_dir.is_dir():
        raise ValueError(f"输出路径不是目录：{output_dir}")

    source_paths = {video.resolve(), subtitles.resolve()}
    seen_targets: set[Path] = set()
    targets: list[tuple[Segment, Path, Path]] = []
    for index, segment in enumerate(segments, 1):
        base = f"{index:02d}_{_segment_filename(segment.title)}"
        video_target = output_dir / f"{base}.mp4"
        srt_target = output_dir / f"{base}.srt"
        resolved = {video_target.resolve(), srt_target.resolve()}
        if plan_output is not None and plan_output.resolve() in resolved:
            raise ValueError("片段计划文件不能与视频或字幕输出文件重名。")
        if resolved & source_paths:
            raise ValueError("输出文件不能覆盖输入视频或输入字幕。")
        if resolved & seen_targets:
            raise ValueError("片段名称产生了重复输出文件，请修改字幕章节标题。")
        seen_targets.update(resolved)
        targets.append((segment, video_target, srt_target))
        print(
            f"{index:02d}. {segment.title}  "
            f"{segment.start:.3f}–{segment.end:.3f} 秒 "
            f"({segment.end - segment.start:.3f} 秒)"
        )
        print(f"    视频：{video_target}")
        print(f"    字幕：{srt_target}")

    if plan_output is not None:
        plan_output.parent.mkdir(parents=True, exist_ok=True)
        plan_output.write_text(
            json.dumps([segment.as_dict() for segment in segments], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"片段计划已保存：{plan_output}")

    if args.dry_run:
        return 0

    for segment, video_target, srt_target in targets:
        render_video(
            video,
            cues,
            video_target,
            start=segment.start,
            end=segment.end,
            font_size=args.font_size,
            position=args.position,
            burn_subtitles=True,
        )
        write_srt(clip_segment_cues(cues, segment), srt_target)
        print(f"已导出：{video_target}")
        print(f"已导出：{srt_target}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captioncut",
        description="在本机编辑字幕、按章节切分视频并批量导出。",
        epilog=(
            "示例：captioncut serve；"
            "captioncut crop video.mp4 --ratio 9:16 --horizontal 70 -o vertical.mp4；"
            "captioncut crop video.mp4 --ratio 9:16 --mode blur -s captions.srt -o vertical.mp4；"
            "captioncut render video.mp4 -s captions.srt -o output.mp4"
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="启动本地视频字幕剪辑台")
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

    chapters = commands.add_parser("chapters", help="按字幕章节或时间点切分视频并批量导出")
    chapters.add_argument("video", help="输入视频文件")
    chapters.add_argument("-s", "--subtitles", required=True, help="输入 SRT 字幕文件")
    chapters.add_argument("-o", "--output", required=True, help="片段视频与字幕的输出目录")
    chapter_source = chapters.add_mutually_exclusive_group(required=True)
    chapter_source.add_argument(
        "--chapters",
        action="store_true",
        help="根据 SRT 中的章节标题切分，默认识别“第X章/节”和 Chapter N",
    )
    chapter_source.add_argument(
        "--points",
        type=lambda value: [float(point.strip()) for point in value.split(",") if point.strip()],
        metavar="秒数列表",
        help="按逗号分隔的内部切分时间点，例如 30,60；起点和视频结尾会自动补齐",
    )
    chapter_source.add_argument(
        "--segments",
        metavar="JSON文件",
        help="读取可手动修改的片段计划 JSON，字段为 name、start、end；导出前按起始时间排序",
    )
    chapters.add_argument(
        "--chapter-pattern",
        help="自定义章节标题正则表达式，仅与 --chapters 一起使用",
    )
    chapters.add_argument("--duration", type=float, help="视频时长（秒），默认由 ffprobe 读取")
    chapters.add_argument("--plan-output", metavar="JSON文件", help="将当前片段计划保存为可编辑的 JSON 文件")
    chapters.add_argument("--dry-run", action="store_true", help="只显示切分计划，不导出文件")
    chapters.add_argument("--font-size", type=int, default=40, help="视频烧录字幕字号，默认 40")
    chapters.add_argument("--position", type=_position, default=8, help="字幕位置，默认距底边 8%%")
    chapters.set_defaults(run=_chapters)

    crop = commands.add_parser(
        "crop",
        help="选择视频画幅与取景方式并导出，可烧录字幕",
        epilog=(
            "示例：\n"
            "  captioncut crop input.mp4 --ratio 9:16 --horizontal 70 --vertical 50 -o vertical.mp4\n"
            "  captioncut crop input.mp4 --ratio 9:16 --mode blur -s captions.srt -o vertical.mp4\n"
            "  captioncut crop input.mp4 --ratio 1:1 --mode blur --horizontal 60 -o square.mp4"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    crop.add_argument("video", help="输入视频文件")
    crop.add_argument("-o", "--output", required=True, help="输出视频文件")
    crop.add_argument(
        "--ratio",
        dest="aspect_ratio",
        required=True,
        choices=("9:16", "1:1", "original", "4:5", "3:4", "16:9"),
        help="导出画幅：9:16 竖屏、1:1 方形、original 保留原比例；兼容 4:5、3:4、16:9 裁切",
    )
    crop.add_argument(
        "--mode",
        choices=("crop", "blur"),
        default="crop",
        help="取景方式：crop 固定位置裁切（默认）；blur 完整画面加模糊背景，支持 9:16、1:1、original",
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

    audio = commands.add_parser("audio-export", help="提取视频完整音轨并转换为常见音频格式")
    audio.add_argument("inputs", nargs="+", metavar="视频或目录", help="输入视频文件或目录；多个文件、目录会批量导出（目录仅扫描一级）")
    audio.add_argument("-o", "--output", required=True, help="单文件输出路径；批量处理时为输出目录")
    audio.add_argument("-f", "--format", choices=("wav", "mp3", "aac"), help="音频格式：wav、mp3 或 aac；默认从单文件扩展名推断，否则为 mp3")
    audio.set_defaults(run=_audio_export)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (OSError, ValueError, VideoError, AudioExportError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
