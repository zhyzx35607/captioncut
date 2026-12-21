"""CaptionCut 的简体中文命令行入口。"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

from .aspect_crop import export_crop
from .audio_ducking import probe_audio_streams, render_audio_ducking_preview
from .audio_export import AudioExportError, audio_duration, export_audio
from .batch_caption_replace import apply_replacements, preview_replacements
from .bilingual_tracks import BilingualTrack, project_overlapping_cues
from .caption_search import search_captions
from .caption_style_presets import PresetStore
from .caption_styles import list_styles
from .highlight_reel import MontageError, export_montage
from .quote_clips import export_dialogue_clip, export_subtitle_range_clip
from .region_blur import export_video as export_region_blur
from .region_blur import preview_frame as preview_region_blur
from .silence_cut import detect_silence, export_kept_segments, select_keep_segments
from .silence_trim import trim_silence_segments
from .subtitle_lint import lint_subtitle_file, render_json, render_markdown
from .subtitle_quality import check_subtitle_quality, check_subtitle_timeline
from .subtitle_chapters import (
    Segment,
    clip_segment_cues,
    normalize_segments,
    segments_from_chapters,
    segments_from_points,
    sort_segments,
)
from .subtitle_translation.cli import register_commands as register_translation_commands
from .subtitle_styles import DEFAULT_STYLE, normalize_style
from .subtitles import (
    ASS_PRESETS,
    SubtitleCue,
    clip_cues,
    convert_subtitle_file,
    convert_subtitle_files,
    export_ass,
    merge_srt_parts,
    parse_srt,
    parse_vtt,
    read_srt,
    read_vtt,
    serialize_srt,
    serialize_vtt,
    shift_cues,
    shift_selected_cues,
    write_srt,
    write_vtt,
)
from .subtitles.excerpt import excerpt_cues, parse_excerpt_time
from .subtitles.readability import split_long_srt_lines
from .subtitles.split import split_cues_by_count
from .two_point_retiming import TwoPointMapping, apply_two_point_retiming
from .vertical_reframe import export_reframe
from .video.render import VideoError, ffprobe_duration, preview_video, render_video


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


def _ass_font_size(value: str) -> int:
    try:
        font_size = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("字幕字号必须是 1 到 300 之间的正整数") from error
    if not 1 <= font_size <= 300:
        raise argparse.ArgumentTypeError("字幕字号必须是 1 到 300 之间的正整数")
    return font_size


def _percentage(value: str) -> int:
    try:
        percent = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("位置请填写 0 到 100 的整数百分比") from error
    if not 0 <= percent <= 100:
        raise argparse.ArgumentTypeError("位置百分比必须在 0 到 100 之间")
    return percent


def _subtitle_color(value: str) -> str:
    if re.fullmatch(r"#[0-9a-fA-F]{6}", value) is None:
        raise argparse.ArgumentTypeError("字幕颜色请使用 #RRGGBB 格式")
    return value.upper()


def _pair_indexes(value: str) -> tuple[int, int]:
    try:
        primary, secondary = (int(part) for part in value.split(":", 1))
    except (ValueError, TypeError) as error:
        raise argparse.ArgumentTypeError("匹配格式应为 主字幕序号:第二语言序号，例如 1:2") from error
    if primary < 1 or secondary < 1:
        raise argparse.ArgumentTypeError("字幕序号从 1 开始")
    return primary - 1, secondary - 1


def _positive_index(value: str) -> int:
    try:
        index = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("字幕序号必须为正整数") from error
    if index < 1:
        raise argparse.ArgumentTypeError("字幕序号从 1 开始")
    return index - 1


def _match_number(value: str) -> int:
    """解析从 1 开始的台词匹配项序号。"""

    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("匹配序号必须为正整数") from error
    if number < 1:
        raise argparse.ArgumentTypeError("匹配序号从 1 开始")
    return number


def _selected_indexes(value: str) -> tuple[int, ...]:
    parts = [part.strip() for part in value.split(",")]
    if not parts or any(not part for part in parts):
        raise argparse.ArgumentTypeError("字幕序号请用逗号分隔，例如 1,3")
    try:
        indexes = [int(part) for part in parts]
    except ValueError as error:
        raise argparse.ArgumentTypeError("字幕序号请用逗号分隔正整数，例如 1,3") from error
    if any(index < 1 for index in indexes):
        raise argparse.ArgumentTypeError("字幕序号从 1 开始")
    return tuple(index - 1 for index in indexes)


def _cue_range(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+):(\d+)", value)
    if match is None:
        raise argparse.ArgumentTypeError("字幕范围格式应为 START:END，例如 2:5")
    start, end = (int(part) for part in match.groups())
    if start < 1 or end < start:
        raise argparse.ArgumentTypeError("字幕范围必须是从 1 开始且结束序号不小于起始序号")
    return start, end


def _non_negative_duration(value: str) -> float:
    try:
        duration = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("保留时长必须是大于或等于 0 的有限数值") from error
    if not math.isfinite(duration) or duration < 0:
        raise argparse.ArgumentTypeError("保留时长必须是大于或等于 0 的有限数值")
    return duration


def _non_negative_video_duration(value: str) -> float:
    try:
        duration = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("视频时长必须是大于或等于 0 的有限数值") from error
    if not math.isfinite(duration) or duration < 0:
        raise argparse.ArgumentTypeError("视频时长必须是大于或等于 0 的有限数值")
    return duration


def _offset(value: str) -> float:
    try:
        offset = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("字幕偏移必须是有限数值") from error
    if not math.isfinite(offset):
        raise argparse.ArgumentTypeError("字幕偏移必须是有限数值")
    return offset


def _offset_list(value: str) -> tuple[float, ...]:
    parts = [part.strip() for part in value.split(",")]
    if not parts or any(not part for part in parts):
        raise argparse.ArgumentTypeError("字幕偏移请用逗号分隔，例如 0,1.5,-0.25")
    try:
        return tuple(_offset(part) for part in parts)
    except argparse.ArgumentTypeError as error:
        raise argparse.ArgumentTypeError(f"{error}；偏移请用逗号分隔") from error


def _non_negative_milliseconds(value: str) -> int:
    try:
        milliseconds = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("毫秒数必须是大于或等于 0 的整数") from error
    if milliseconds < 0:
        raise argparse.ArgumentTypeError("毫秒数必须是大于或等于 0 的整数")
    return milliseconds


def _add_subtitle_offset_options(
    command: argparse.ArgumentParser, *, required: bool = False
) -> None:
    offset = command.add_mutually_exclusive_group(required=required)
    offset.add_argument(
        "--offset",
        type=_offset,
        default=0,
        metavar="秒",
        help="有符号的整体字幕偏移秒数，正数延后、负数提前",
    )
    offset.add_argument(
        "--advance-ms",
        type=_non_negative_milliseconds,
        metavar="毫秒",
        help="将字幕提前指定毫秒数，正数表示提前；与 --offset、--delay-ms 互斥",
    )
    offset.add_argument(
        "--delay-ms",
        type=_non_negative_milliseconds,
        metavar="毫秒",
        help="将字幕延后指定毫秒数，正数表示延后；与 --offset、--advance-ms 互斥",
    )


def _subtitle_offset(args: argparse.Namespace) -> float:
    advance_ms = getattr(args, "advance_ms", None)
    delay_ms = getattr(args, "delay_ms", None)
    if advance_ms is not None:
        return -advance_ms / 1000
    if delay_ms is not None:
        return delay_ms / 1000
    return getattr(args, "offset", 0)


def _positive_duration(value: str) -> float:
    duration = _non_negative_duration(value)
    if duration <= 0:
        raise argparse.ArgumentTypeError("时长必须大于 0 秒")
    return duration


def _positive_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("每份字幕条数必须为正整数") from error
    if count < 1:
        raise argparse.ArgumentTypeError("每份字幕条数必须为正整数")
    return count


def _positive_char_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("每行最大字符数必须为正整数") from error
    if count < 1:
        raise argparse.ArgumentTypeError("每行最大字符数必须为正整数")
    return count


def _read_subtitles(path: str | Path) -> list[SubtitleCue]:
    source = Path(path)
    try:
        cues = read_vtt(source) if source.suffix.lower() == ".vtt" else read_srt(source)
    except UnicodeError as error:
        raise ValueError(f"字幕文件编码无效，请使用 UTF-8 编码：{path}") from error
    except OSError as error:
        raise ValueError(f"无法读取字幕文件：{path}（{error}）") from error
    if not cues:
        raise ValueError(f"字幕文件没有可用的字幕内容：{path}")
    return cues


def _write_subtitles(cues: Iterable[SubtitleCue], path: str | Path) -> Path:
    target = Path(path)
    if target.suffix.lower() == ".vtt":
        return write_vtt(cues, target)
    return write_srt(cues, target)


def _shift_subtitles(cues: list[SubtitleCue], offset: float) -> list[SubtitleCue]:
    shifted = shift_cues(cues, offset)
    if cues and not shifted:
        raise ValueError("字幕偏移后没有可用字幕，请减小负偏移量或调整字幕时间。")
    return shifted


def _validate_offset_cues(video: Path, cues: list[SubtitleCue], offset: float) -> None:
    if not offset or not cues:
        return
    duration = ffprobe_duration(video)
    latest_end = max(cue.end for cue in cues)
    if latest_end > duration:
        raise ValueError(
            f"字幕偏移后超出源视频时长（字幕结束：{latest_end:.3f} 秒，"
            f"视频时长：{duration:.3f} 秒），请调整 --offset 或字幕时间。"
        )


def _render_style(args: argparse.Namespace) -> tuple[dict[str, object] | None, int]:
    style: dict[str, object] | None = None
    if args.style_file:
        style_path = Path(args.style_file).expanduser()
        style = normalize_style(json.loads(style_path.read_text(encoding="utf-8")))
    elif args.style_preset:
        built_in_presets = list_styles()
        preset = next(
            (
                item
                for item in built_in_presets
                if item["id"] == args.style_preset
                or item["name"].casefold() == args.style_preset.casefold()
            ),
            None,
        )
        if preset is None:
            workspace = Path(args.workspace or Path.cwd() / ".captioncut").expanduser()
            saved_presets = PresetStore(workspace / "subtitle-style-presets.json").list()
            preset = next(
                (
                    item
                    for item in saved_presets
                    if item["id"] == args.style_preset
                    or item["name"].casefold() == args.style_preset.casefold()
                ),
                None,
            )
        if preset is None:
            raise ValueError(f"字幕样式预设不存在：{args.style_preset}")
        style = normalize_style(preset["style"])

    has_style_override = any(
        value is not None
        for value in (args.color, args.position_x, args.position_y)
    )
    if style is None and has_style_override:
        style = dict(DEFAULT_STYLE)
        if isinstance(args.position, int):
            style["position_y"] = 100 - args.position
        else:
            style["position_y"] = {"bottom": 92, "center": 50, "top": 8}[args.position]

    if style is not None:
        for key, value in (
            ("font_size", args.font_size),
            ("color", args.color),
            ("position_x", args.position_x),
            ("position_y", args.position_y),
        ):
            if value is not None:
                style[key] = value

    return style, 40 if args.font_size is None else args.font_size


def _bilingual_track(primary: str | Path, args: argparse.Namespace) -> BilingualTrack:
    secondary = Path(args.secondary_subtitles).expanduser()
    primary_path = Path(primary).expanduser()
    track = BilingualTrack(
        _read_subtitles(primary_path),
        _read_subtitles(secondary),
        source_paths=(primary_path, secondary),
    )
    for index in args.unpair_primary or []:
        track.unpair(primary_index=index)
    for index in args.unpair_secondary or []:
        track.unpair(secondary_index=index)
    for primary_index, secondary_index in args.pair or []:
        track.pair(primary_index, secondary_index)
    return track


def _print_alignment(track: BilingualTrack) -> None:
    for row in track.rows:
        primary_index = "—" if row.primary_index is None else str(row.primary_index + 1)
        secondary_index = "—" if row.secondary_index is None else str(row.secondary_index + 1)
        primary_text = row.primary.text.replace("\n", " / ") if row.primary else "（未匹配）"
        secondary_text = row.secondary.text.replace("\n", " / ") if row.secondary else "（未匹配）"
        status = "已匹配" if row.matched else "未匹配"
        print(
            f"{status} {row.start:.3f}–{row.end:.3f} 秒 | "
            f"主字幕 {primary_index}: {primary_text} | 第二语言 {secondary_index}: {secondary_text}"
        )
        if not row.matched:
            if row.primary_index is not None:
                print(
                    f"时间对齐冲突：主字幕第 {row.primary_index + 1} 条当前未匹配第二语言字幕"
                    f"（{row.start:.3f}–{row.end:.3f} 秒）。"
                )
            else:
                print(
                    f"时间对齐冲突：第二语言第 {row.secondary_index + 1} 条当前未匹配主字幕"
                    f"（{row.start:.3f}–{row.end:.3f} 秒）。"
                )
    for conflict in track.conflicts:
        print(
            f"时间对齐冲突：{conflict.message} "
            f"相关时间范围：{conflict.start:.3f}–{conflict.end:.3f} 秒。"
        )


def _has_unresolved_alignment_conflicts(track: BilingualTrack) -> bool:
    return bool(track.conflicts) or any(not row.matched for row in track.rows)


def _add_bilingual_options(command: argparse.ArgumentParser, *, required: bool = False) -> None:
    command.add_argument(
        "--secondary-subtitles",
        required=required,
        metavar="字幕文件",
        help=f"{'必填' if required else '可选'}，导入第二语言 SRT 或 VTT，与主字幕按时间重叠对齐",
    )
    command.add_argument(
        "--subtitle-mode",
        choices=("bilingual", "primary", "secondary"),
        default="bilingual",
        help="双语导出时显示两行，或只显示主字幕/第二语言；默认 bilingual",
    )
    command.add_argument(
        "--pair",
        action="append",
        type=_pair_indexes,
        default=[],
        metavar="主序号:副序号",
        help="手动匹配字幕序号（从 1 开始），可重复指定",
    )
    command.add_argument(
        "--unpair-primary",
        action="append",
        type=_positive_index,
        default=[],
        metavar="序号",
        help="解除指定主字幕的匹配，可重复指定",
    )
    command.add_argument(
        "--unpair-secondary",
        action="append",
        type=_positive_index,
        default=[],
        metavar="序号",
        help="解除指定第二语言字幕的匹配，可重复指定",
    )


def _add_render_style_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--font-size", type=int, help="覆盖样式中的字幕字号，范围 8–200；默认 40")
    command.add_argument("--color", type=_subtitle_color, metavar="#RRGGBB", help="覆盖样式中的字幕颜色")
    command.add_argument("--position-x", type=_percentage, metavar="百分比", help="覆盖样式中的水平位置，0 为左侧、100 为右侧")
    command.add_argument("--position-y", type=_percentage, metavar="百分比", help="覆盖样式中的垂直位置，0 为顶部、100 为底部")
    style_source = command.add_mutually_exclusive_group()
    style_source.add_argument(
        "--style-file",
        metavar="JSON文件",
        help="读取字幕样式 JSON 文件，包含字体、颜色、描边、背景、边距和位置",
    )
    style_source.add_argument(
        "--style-preset",
        metavar="名称或编号",
        help=(
            "字幕样式预设：classic/经典白字、yellow/醒目黄字、"
            "soft-box/半透明底板、solid-box/纯色底板；也可选择已保存预设"
        ),
    )
    command.add_argument(
        "--workspace",
        metavar="目录",
        help="字幕样式预设所在工作区，默认当前目录下的 .captioncut",
    )
    command.add_argument(
        "--position",
        type=_position,
        default=8,
        help="字幕位置：距画面底边百分比（0–100）或 bottom、center、top，默认 8",
    )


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
    subtitle_output = Path(args.srt_output).expanduser() if args.srt_output else None

    offset = _subtitle_offset(args)
    if args.secondary_subtitles:
        track = _bilingual_track(subtitles, args)
        if (
            subtitle_output is not None
            and args.subtitle_mode == "bilingual"
            and _has_unresolved_alignment_conflicts(track)
        ):
            _print_alignment(track)
            raise ValueError("存在时间对齐冲突，已取消合并字幕导出；请先修正冲突后重试。")
        cues = _shift_subtitles(track.visible_cues(args.subtitle_mode), offset)
    else:
        if args.pair or args.unpair_primary or args.unpair_secondary:
            raise ValueError("手动匹配需要同时指定 --secondary-subtitles。")
        if args.subtitle_mode != "bilingual":
            raise ValueError("--subtitle-mode 需要同时指定 --secondary-subtitles。")
        cues = _shift_subtitles(_read_subtitles(subtitles), offset)
    _validate_offset_cues(video, cues, offset)
    clipped = clip_cues(cues, 0 if args.start is None else args.start, args.end)
    if subtitle_output is not None:
        protected_files = {video.resolve(), subtitles.resolve(), output.resolve()}
        if args.secondary_subtitles:
            protected_files.add(Path(args.secondary_subtitles).expanduser().resolve())
        if subtitle_output.resolve() in protected_files:
            raise ValueError("字幕输出路径不能覆盖输入视频、输入字幕或视频成片。")
    protected_sources = {video.resolve(), subtitles.resolve()}
    if args.secondary_subtitles:
        protected_sources.add(Path(args.secondary_subtitles).expanduser().resolve())
    if output.resolve() in protected_sources:
        raise ValueError("视频输出路径不能覆盖输入视频或输入字幕文件。")

    style, font_size = _render_style(args)

    render_video(
        video,
        cues,
        output,
        start=args.start,
        end=args.end,
        font_size=font_size,
        position=args.position,
        burn_subtitles=True,
        style=style,
    )
    if subtitle_output is not None:
        _write_subtitles(clipped, subtitle_output)

    print(f"视频已导出：{output}")
    if subtitle_output is not None:
        print(f"字幕文件已导出：{subtitle_output}")
    return 0


def _burn(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser()
    if subtitles.suffix.lower() not in {".srt", ".vtt"}:
        raise ValueError("输入字幕格式仅支持 .srt 和 .vtt 文件。")
    if _paths_identify_same_file(output, video) or _paths_identify_same_file(output, subtitles):
        raise ValueError("视频输出路径不能覆盖输入视频或输入字幕文件。")

    cues = _read_subtitles(subtitles)
    style, font_size = _render_style(args)
    render_video(
        video,
        cues,
        output,
        font_size=font_size,
        position=args.position,
        burn_subtitles=True,
        style=style,
    )
    print(f"字幕已烧录，视频已导出：{output}")
    return 0


def _preview(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser()
    if output.resolve() in {video.resolve(), subtitles.resolve()}:
        raise ValueError("预览输出路径不能覆盖输入视频或输入字幕文件。")

    style = dict(DEFAULT_STYLE)
    style.update(
        {
            "font_size": args.font_size,
            "color": args.color or DEFAULT_STYLE["color"],
            "position_x": DEFAULT_STYLE["position_x"] if args.position_x is None else args.position_x,
            "position_y": DEFAULT_STYLE["position_y"] if args.position_y is None else args.position_y,
        }
    )
    offset = _subtitle_offset(args)
    cues = _shift_subtitles(_read_subtitles(subtitles), offset)
    _validate_offset_cues(video, cues, offset)
    preview_video(
        video,
        cues,
        output,
        start=args.start,
        duration=args.duration,
        style=style,
    )
    first_cue = min(cues, key=lambda cue: cue.start)
    print(
        f"偏移后首条有效字幕时间：{first_cue.start:.3f}–{first_cue.end:.3f} 秒。"
    )
    if first_cue.start > 0:
        print(f"字幕从视频开始后 {first_cue.start:.3f} 秒才出现，视频起点处没有字幕。")
    print(f"预览视频已导出：{output}")
    return 0


def _bilingual_align(args: argparse.Namespace) -> int:
    primary = Path(args.subtitles).expanduser()
    track = _bilingual_track(primary, args)
    _print_alignment(track)
    if args.overlap_output:
        output = Path(args.overlap_output).expanduser()
        sources = (primary, Path(args.secondary_subtitles).expanduser())
        if any(_paths_identify_same_file(output, source) for source in sources):
            raise ValueError("重叠投影输出路径不能覆盖导入的原字幕文件。")
        projected_cues, unmatched_count = project_overlapping_cues(
            track.primary, track.secondary
        )
        _write_subtitles(projected_cues, output)
        paired_count = len(projected_cues) - unmatched_count
        print(f"重叠配对主字幕：{paired_count} 条；未匹配主字幕：{unmatched_count} 条。")
        print(f"重叠投影字幕已导出：{output}")
    if args.srt_output:
        if _has_unresolved_alignment_conflicts(track):
            raise ValueError("存在时间对齐冲突，已取消合并字幕导出；请先修正冲突后重试。")
        output = Path(args.srt_output).expanduser()
        sources = (primary, Path(args.secondary_subtitles).expanduser())
        if any(_paths_identify_same_file(output, source) for source in sources):
            raise ValueError("合并字幕输出路径不能覆盖导入的原字幕文件。")
        _write_subtitles(track.visible_cues(args.subtitle_mode), output)
        print(f"合并字幕已导出：{output}")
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
        offset = _subtitle_offset(args)
        cues = _shift_subtitles(_read_subtitles(subtitles_path), offset)
        _validate_offset_cues(video, cues, offset)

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


def _retime(args: argparse.Namespace) -> int:
    """按双锚点线性校准字幕时间，并预览或导出新的 SRT 或 VTT 文件。"""

    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser() if args.output else None
    if args.preview_only and output is not None:
        raise ValueError("--preview-only 不能与 -o/--output 同时使用。")
    if not args.preview_only and output is None:
        raise ValueError("导出字幕时必须指定 -o/--output；仅预览请使用 --preview-only。")
    if output is not None and _paths_identify_same_file(subtitles, output):
        raise ValueError("字幕输出路径不能覆盖导入的原字幕文件。")

    mapping = TwoPointMapping(args.source_a, args.target_a, args.source_b, args.target_b)
    original_cues = _read_subtitles(subtitles)
    cues = apply_two_point_retiming(
        original_cues,
        mapping.source_a,
        mapping.target_a,
        mapping.source_b,
        mapping.target_b,
    )
    source_start = min(cue.start for cue in original_cues)
    source_end = max(cue.end for cue in original_cues)
    target_start = min(cue.start for cue in cues)
    target_end = max(cue.end for cue in cues)
    offset_a = mapping.target_a - mapping.source_a
    offset_b = mapping.target_b - mapping.source_b
    summary = "\n".join(
        (
            f"锚点 A（原字幕 → 视频）：{mapping.source_a:.3f} 秒 → "
            f"{mapping.map_time(mapping.source_a):.3f} 秒",
            f"锚点 B（原字幕 → 视频）：{mapping.source_b:.3f} 秒 → "
            f"{mapping.map_time(mapping.source_b):.3f} 秒",
            f"线性倍率：{mapping.scale:.6f} 倍",
            f"锚点偏移（视频 − 原字幕）：A {offset_a:+.3f} 秒，B {offset_b:+.3f} 秒"
            f"（变化 {offset_b - offset_a:+.3f} 秒）",
            f"整轨跨度：{source_start:.3f}–{source_end:.3f} 秒"
            f"（{source_end - source_start:.3f} 秒） → "
            f"{target_start:.3f}–{target_end:.3f} 秒"
            f"（{target_end - target_start:.3f} 秒）",
        )
    )
    if args.preview_only:
        print(summary)
        print("仅预览，未写入输出文件。")
        return 0

    assert output is not None
    _write_subtitles(cues, output)
    print(summary)
    print(f"调整后的字幕已导出：{output}")
    return 0


def _highlight_reel(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser()
    subtitle_output = Path(args.srt_output).expanduser()
    protected_sources = {video.resolve(), subtitles.resolve()}
    if output.resolve() in protected_sources:
        raise ValueError("合集视频输出路径不能覆盖输入视频或字幕文件。")
    if subtitle_output.resolve() in protected_sources | {output.resolve()}:
        raise ValueError("合集字幕输出路径不能覆盖输入文件或合集视频。")

    selected = [index for group in args.select for index in group]
    if subtitle_output.suffix.lower() == ".vtt":
        with tempfile.TemporaryDirectory(prefix="captioncut-") as temporary_directory:
            temporary_srt = Path(temporary_directory) / "captions.srt"
            plan = export_montage(
                video,
                _read_subtitles(subtitles),
                selected,
                output,
                temporary_srt,
                pre_roll=args.padding,
                post_roll=args.padding,
            )
            _write_subtitles(plan.subtitles, subtitle_output)
    else:
        plan = export_montage(
            video,
            _read_subtitles(subtitles),
            selected,
            output,
            subtitle_output,
            pre_roll=args.padding,
            post_roll=args.padding,
        )
    print(f"精彩合集已导出，预计时长 {plan.duration:.3f} 秒：{output}")
    print(f"重新计时的字幕已导出：{subtitle_output}")
    return 0


def _subtitle_range_clip(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser()
    srt_output = Path(args.srt_output).expanduser() if args.srt_output else output.with_suffix(".srt")
    if any(_paths_identify_same_file(output, source) for source in (video, subtitles)):
        raise ValueError("片段视频输出路径不能覆盖输入视频或字幕文件。")
    if any(_paths_identify_same_file(srt_output, source) for source in (video, subtitles, output)):
        raise ValueError("片段字幕输出路径不能覆盖输入文件或片段视频。")
    if output.suffix.lower() != ".mp4":
        raise ValueError("片段视频输出文件必须使用 .mp4 扩展名。")
    if srt_output.suffix.lower() != ".srt":
        raise ValueError("片段字幕输出文件必须使用 .srt 扩展名。")
    for target in (output, srt_output):
        if target.exists() or target.is_symlink():
            raise ValueError(f"输出文件已存在，不能覆盖：{target}")

    first_cue, last_cue = args.cue_range
    result = export_subtitle_range_clip(video, subtitles, first_cue, last_cue, output, srt_output)
    start, end = float(result["start"]), float(result["end"])
    print(f"已导出字幕范围 {first_cue}:{last_cue}（含首尾），源时间范围 {start:.3f}–{end:.3f} 秒。")
    print(f"MP4 片段已导出：{output}")
    print(f"时间轴归零的 SRT 字幕已导出：{srt_output}")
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


def _audio_duck(args: argparse.Namespace) -> int:
    video = Path(args.video).expanduser()
    if args.list_tracks:
        for stream in probe_audio_streams(video):
            details = [stream.codec]
            if stream.title:
                details.append(stream.title)
            if stream.language:
                details.append(stream.language)
            print(f"音轨 {stream.index}：{' · '.join(details)}")
        return 0

    if not args.output:
        raise ValueError("导出时请指定 -o 输出路径。")
    output = Path(args.output).expanduser()
    if output.resolve() == video.resolve():
        raise ValueError("自动压低输出路径不能覆盖输入视频。")

    print(
        f"自动压低参数：旁白轨道 {args.voice_track}，背景降低 {args.amount_db:g} dB，"
        f"恢复时长 {args.recovery_seconds:g} 秒"
    )
    if args.preview:
        render_audio_ducking_preview(
            video,
            output,
            start=args.start,
            end=args.end,
            voice_track=args.voice_track,
            amount_db=args.amount_db,
            recovery_seconds=args.recovery_seconds,
        )
        print(f"自动压低试听已导出：{output}")
    else:
        render_video(
            video,
            [],
            output,
            start=args.start,
            end=args.end,
            burn_subtitles=False,
            duck_voice_track=args.voice_track,
            duck_amount_db=args.amount_db,
            duck_recovery_seconds=args.recovery_seconds,
        )
        print(f"自动压低成片已导出：{output}")
    return 0


def _region_blur(args: argparse.Namespace) -> int:
    """按 JSON 区域计划预览打码帧并导出固定区域模糊副本。"""

    video = Path(args.video).expanduser()
    regions_path = Path(args.regions).expanduser()
    output = Path(args.output).expanduser()
    if output.resolve() in {video.resolve(), regions_path.resolve()}:
        raise ValueError("模糊视频输出路径不能覆盖输入视频或区域计划文件。")
    try:
        data = json.loads(regions_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取区域计划 JSON：{regions_path}") from error
    if isinstance(data, dict):
        data = data.get("regions")
    if not isinstance(data, list):
        raise ValueError("区域计划格式无效：请使用区域对象数组，或包含 regions 数组的对象。")

    if args.preview_at is not None:
        preview_output = Path(args.preview_output).expanduser()
        if preview_output.resolve() in {video.resolve(), regions_path.resolve(), output.resolve()}:
            raise ValueError("预览图片输出路径不能覆盖输入文件或视频输出文件。")
        preview_region_blur(video, args.preview_at, data, preview_output)
        print(f"打码预览帧已导出：{preview_output}")

    export_region_blur(video, data, output)
    print(f"模糊视频副本已导出（固定区域不跟踪移动目标）：{output}")
    return 0


def _silence_plan(args: argparse.Namespace) -> int:
    """检测静音，或根据可编辑计划剪掉选中的候选区间。"""

    video = Path(args.video).expanduser()
    output = Path(args.output).expanduser() if args.output else None
    plan_output = Path(args.plan_output).expanduser() if args.plan_output else None
    plan_input = Path(args.segments).expanduser() if args.segments else None

    if plan_input is not None and plan_output is not None:
        raise ValueError("--segments 和 --plan-output 不能同时使用。")
    if output is not None and output.resolve() == video.resolve():
        raise ValueError("视频输出路径不能覆盖输入视频文件。")
    if plan_output is not None and plan_output.resolve() in {
        video.resolve(), output.resolve() if output is not None else None
    }:
        raise ValueError("静音计划文件不能覆盖输入视频或视频输出文件。")
    if output is None and not args.dry_run and plan_output is None:
        raise ValueError("请指定 -o 导出成片，或使用 --dry-run/--plan-output 只生成检测计划。")

    try:
        duration = min(ffprobe_duration(video), audio_duration(video))
    except AudioExportError as error:
        raise VideoError(str(error)) from error

    if plan_input is None:
        detected = detect_silence(
            video, noise_db=args.noise_db, min_duration=args.min_duration
        )
        removable = trim_silence_segments(
            detected,
            keep_before=args.keep_before,
            keep_after=args.keep_after,
        )
        segments = [
            {"start": item.start, "end": item.end, "duration": item.duration, "remove": True}
            for item in removable
        ]
    else:
        try:
            plan = json.loads(plan_input.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"无法读取静音计划：{plan_input}") from error
        if not isinstance(plan, dict) or not isinstance(plan.get("segments"), list):
            raise ValueError("静音计划格式无效：需要包含 segments 数组。")
        segments = []
        previous_end = 0.0
        for index, item in enumerate(plan["segments"], 1):
            if not isinstance(item, dict):
                raise ValueError(f"静音计划第 {index} 段必须是对象。")
            try:
                start, end = float(item["start"]), float(item["end"])
            except (KeyError, TypeError, ValueError, OverflowError) as error:
                raise ValueError(f"静音计划第 {index} 段缺少有效的 start/end。") from error
            remove = item.get("remove", True)
            if (
                not math.isfinite(start) or not math.isfinite(end)
                or start < previous_end or end <= start or end > duration
            ):
                raise ValueError(f"静音计划第 {index} 段时间无效、重叠或超出视频时长。")
            if not isinstance(remove, bool):
                raise ValueError(f"静音计划第 {index} 段的 remove 必须是 true 或 false。")
            segments.append({"start": start, "end": end, "duration": end - start, "remove": remove})
            previous_end = end

    removed_duration = sum(item["duration"] for item in segments if item["remove"])

    print(f"视频时长：{duration:.2f} 秒；检测到 {len(segments)} 段静音，建议剪除 {removed_duration:.2f} 秒。")
    if segments:
        for index, item in enumerate(segments, 1):
            action = "剪除" if item["remove"] else "保留"
            print(f"{index:02d}. {item['start']:.3f}–{item['end']:.3f} 秒（{item['duration']:.3f} 秒，{action}）")
    else:
        print("没有符合音量阈值和最短时长的静音区间。")

    if plan_output is not None:
        plan_output.parent.mkdir(parents=True, exist_ok=True)
        plan_output.write_text(
            json.dumps(
                {
                    "video": video.name,
                    "duration": duration,
                    "noise_db": args.noise_db,
                    "min_duration": args.min_duration,
                    "keep_before": args.keep_before,
                    "keep_after": args.keep_after,
                    "segments": segments,
                },
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )
        print(f"可编辑的静音计划已保存：{plan_output}")

    if args.dry_run or output is None:
        return 0
    kept = select_keep_segments(duration, segments)
    export_kept_segments(video, output, kept)
    kept_duration = sum(end - start for start, end in kept)
    print(f"成片已导出：{output}（预计时长 {kept_duration:.2f} 秒）")
    return 0


def _lint(args: argparse.Namespace) -> int:
    subtitle_path = Path(args.file).expanduser()
    output_path = Path(args.output).expanduser() if args.output else None
    if output_path is not None and _paths_identify_same_file(output_path, subtitle_path):
        raise ValueError("报告输出路径不能覆盖输入字幕文件。")
    if args.media_duration is not None and not args.timeline:
        raise ValueError("--media-duration 必须与 --timeline 一起使用。")
    if args.timeline:
        if subtitle_path.suffix.lower() not in {".srt", ".vtt"}:
            raise ValueError("不支持的字幕格式：仅支持 .srt 和 .vtt 文件。")
        cues = _read_subtitles(subtitle_path)
        issues = check_subtitle_timeline(cues, media_duration=args.media_duration)
        issue_labels = {
            "out_of_order": "字幕时间顺序倒退",
            "overlap": "字幕时间重叠",
            "beyond_duration": "超出媒体时长",
        }
        report = {
            "source": str(subtitle_path),
            "format": subtitle_path.suffix.lower().lstrip("."),
            "media_duration": args.media_duration,
            "issue_count": len(issues),
            "issues": [
                {
                    "line_number": cues[issue.cue_index - 1].source_line,
                    "subtitle_index": issue.cue_index,
                    "related_line_number": (
                        None
                        if issue.related_cue_index is None
                        else cues[issue.related_cue_index - 1].source_line
                    ),
                    "related_subtitle_index": issue.related_cue_index,
                    "time_range": f"{issue.start:.3f}–{issue.end:.3f} 秒",
                    "issue_type": issue_labels[issue.kind],
                    "message": issue.message,
                }
                for issue in issues
            ],
        }
        if args.format == "json":
            rendered = render_json(report)
        else:
            rows = [
                "# 字幕时间线检查报告",
                "",
                f"- 文件：{report['source']}",
                f"- 格式：{report['format']}",
                (
                    f"- 媒体时长：{args.media_duration:.3f} 秒"
                    if args.media_duration is not None
                    else "- 媒体时长：未指定"
                ),
                f"- 问题数量：{report['issue_count']}",
                "",
                "| 字幕行号 | 字幕序号 | 关联行号 | 关联字幕序号 | 时间范围 | 问题类型 | 问题说明 |",
                "| ---: | ---: | ---: | ---: | --- | --- | --- |",
            ]
            for issue in report["issues"]:
                values = (
                    issue["line_number"],
                    issue["subtitle_index"],
                    issue["related_line_number"]
                    if issue["related_line_number"] is not None
                    else "—",
                    issue["related_subtitle_index"]
                    if issue["related_subtitle_index"] is not None
                    else "—",
                    issue["time_range"],
                    issue["issue_type"],
                    issue["message"],
                )
                escaped = [
                    str(value).replace("|", "\\|").replace("\n", "<br>")
                    for value in values
                ]
                rows.append("| " + " | ".join(escaped) + " |")
            rendered = "\n".join(rows)
    if getattr(args, "quality", False):
        cues = _read_subtitles(subtitle_path)
        issues = check_subtitle_quality(cues)
        quality_labels = {
            "gap": "字幕空档",
            "overlap": "字幕重叠",
            "out_of_order": "字幕时间顺序倒退",
            "reading_speed": "阅读速度",
        }
        quality_units = {
            "gap": "秒",
            "overlap": "秒",
            "out_of_order": "秒",
            "reading_speed": "字/秒",
        }
        report = {
            "source": str(subtitle_path),
            "format": subtitle_path.suffix.lower().lstrip("."),
            "issue_count": len(issues),
            "issues": [
                {
                    "subtitle_index": issue.cue_index,
                    "related_subtitle_index": issue.related_cue_index,
                    "subtitle_time": (
                        f"{cues[issue.cue_index - 1].start:.3f}–"
                        f"{cues[issue.cue_index - 1].end:.3f} 秒"
                    ),
                    "related_subtitle_time": (
                        None
                        if issue.related_cue_index is None
                        else (
                            f"{cues[issue.related_cue_index - 1].start:.3f}–"
                            f"{cues[issue.related_cue_index - 1].end:.3f} 秒"
                        )
                    ),
                    "check_time": f"{issue.start:.3f}–{issue.end:.3f} 秒",
                    "issue_type": quality_labels[issue.kind],
                    "unit": quality_units[issue.kind],
                    "value": issue.value,
                    "threshold": issue.threshold,
                    "message": issue.message,
                }
                for issue in issues
            ],
        }
        if args.format == "json":
            rendered = render_json(report)
        elif issues:
            rows = [
                "# 字幕质量检查报告",
                "",
                f"- 文件：{report['source']}",
                f"- 格式：{report['format']}",
                f"- 问题数量：{report['issue_count']}",
                "",
                "| 字幕序号 | 关联字幕序号 | 字幕时间 | 关联字幕时间 | 检查时间 | 问题类型 | 检测值 | 阈值 | 问题说明 |",
                "| ---: | ---: | --- | --- | --- | --- | ---: | ---: | --- |",
            ]
            for issue in report["issues"]:
                values = (
                    issue["subtitle_index"],
                    issue["related_subtitle_index"] or "—",
                    issue["subtitle_time"],
                    issue["related_subtitle_time"] or "—",
                    issue["check_time"],
                    issue["issue_type"],
                    f"{issue['value']:.2f} {issue['unit']}",
                    f"{issue['threshold']:.2f} {issue['unit']}",
                    issue["message"],
                )
                escaped = [
                    str(value).replace("|", "\\|").replace("\n", "<br>")
                    for value in values
                ]
                rows.append("| " + " | ".join(escaped) + " |")
            rendered = "\n".join(rows)
        else:
            rendered = "\n".join(
                (
                    "# 字幕质量检查报告",
                    "",
                    f"- 文件：{report['source']}",
                    f"- 格式：{report['format']}",
                    "- 检查通过，未发现字幕质量问题。",
                )
            )
    elif not args.timeline:
        report = lint_subtitle_file(subtitle_path, max_chars=args.max_chars)
        rendered = render_json(report) if args.format == "json" else render_markdown(report)
    if output_path is not None:
        output_path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
        if not rendered.endswith("\n"):
            sys.stdout.write("\n")
    return 0


def _subtitle_convert(args: argparse.Namespace) -> int:
    source = Path(args.input).expanduser()
    output = Path(args.output).expanduser()
    converted = convert_subtitle_file(source, output)
    print(f"字幕格式转换完成：{source} → {converted}")
    return 0


def _subtitle_search(args: argparse.Namespace) -> int:
    source = Path(args.file).expanduser()
    cues = _read_subtitles(source)
    matches = search_captions(
        [
            {"start": cue.start, "end": cue.end, "text": cue.text}
            for cue in cues
        ],
        args.keyword,
    )
    if not matches:
        print(f"未找到包含“{args.keyword}”的字幕。")
        return 0

    print(f"找到 {len(matches)} 条字幕：")
    for match in matches:
        print(
            f"{match['index'] + 1}. "
            f"{match['start']:.3f}–{match['end']:.3f} 秒  "
            f"{match['text']}"
        )
    return 0


def _dialogue_clip(args: argparse.Namespace) -> int:
    """显示台词匹配项，经明确选择后导出带前后留白的片段。"""

    video = Path(args.video).expanduser()
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser()
    subtitle_output = (
        Path(args.subtitle_output).expanduser()
        if args.subtitle_output
        else output.with_suffix(".srt")
    )

    if not args.keyword.strip():
        raise ValueError("搜索关键词不能为空。")
    if subtitles.suffix.lower() not in {".srt", ".vtt"}:
        raise ValueError("输入字幕必须使用 .srt 或 .vtt 扩展名。")

    cues = _read_subtitles(subtitles)
    matches = search_captions(
        [{"start": cue.start, "end": cue.end, "text": cue.text} for cue in cues],
        args.keyword,
    )
    if not matches:
        print(f"未找到包含“{args.keyword}”的字幕，未导出视频。")
        return 0

    print(f"找到 {len(matches)} 条匹配字幕：")
    for number, match in enumerate(matches, start=1):
        print(
            f"匹配项 {number}（原字幕序号 {match['index'] + 1}）："
            f"{match['start']:.3f}–{match['end']:.3f} 秒"
        )
        print(f"台词：{match['text']}")

    match_number = args.match
    if match_number is None:
        try:
            selected = input(f"请输入要导出的匹配项序号（1–{len(matches)}）：").strip()
        except (EOFError, OSError) as error:
            raise ValueError("未选择匹配项，交互式选择需要输入匹配项序号。") from error
        try:
            match_number = int(selected)
        except ValueError as error:
            raise ValueError("匹配项序号必须是正整数。") from error
        if match_number < 1 or match_number > len(matches):
            raise ValueError(f"匹配项序号超出范围，请填写 1 到 {len(matches)}。")
    elif match_number > len(matches):
        raise ValueError(f"匹配项序号超出范围，请填写 1 到 {len(matches)}。")

    if output.suffix.lower() != ".mp4":
        raise ValueError("视频输出文件必须使用 .mp4 扩展名。")
    if subtitle_output.suffix.lower() != ".srt":
        raise ValueError("字幕输出文件必须使用 .srt 扩展名。")

    result = export_dialogue_clip(
        video,
        subtitles,
        args.keyword,
        output,
        subtitle_output,
        match_number=match_number,
        before=args.before,
        after=args.after,
        cues=cues,
    )
    source_number = matches[match_number - 1]["index"] + 1
    print(
        f"已导出匹配项 {match_number}（原字幕序号 {source_number}），"
        f"源时间范围 {float(result['start']):.3f}–{float(result['end']):.3f} 秒。"
    )
    print(f"MP4 片段已导出：{output}")
    print(f"时间轴归零的 SRT 字幕已导出：{subtitle_output}")
    return 0


def _subtitle_convert_batch(args: argparse.Namespace) -> int:
    sources = [Path(value).expanduser() for value in args.inputs]
    output_directory = Path(args.output_dir).expanduser()
    converted = convert_subtitle_files(
        sources,
        output_directory,
        target_format=args.format,
    )
    for source, output in zip(sources, converted):
        print(f"字幕格式转换完成：{source} → {output}")
    return 0


def _srt_split(args: argparse.Namespace) -> int:
    source = Path(args.input).expanduser()
    output_directory = Path(args.output_dir).expanduser()
    if source.suffix.lower() != ".srt":
        raise ValueError("输入字幕必须是 .srt 文件。")

    try:
        cues = read_srt(source)
    except UnicodeError as error:
        raise ValueError(f"SRT 字幕编码无效，请使用 UTF-8 编码：{source}") from error
    except OSError as error:
        raise ValueError(f"无法读取 SRT 字幕文件：{source}（{error}）") from error
    except ValueError as error:
        raise ValueError(f"SRT 字幕格式无效：{error}") from error
    if not cues:
        raise ValueError(f"SRT 字幕文件没有可用的字幕内容：{source}")

    groups = split_cues_by_count(cues, args.per_file)
    if output_directory.exists() and not output_directory.is_dir():
        raise ValueError(f"输出路径不是目录：{output_directory}")

    targets = [
        output_directory / f"{source.stem}_part_{index:03d}.srt"
        for index in range(1, len(groups) + 1)
    ]
    source_resolved = source.resolve()
    for target in targets:
        if target.resolve() == source_resolved or _paths_identify_same_file(source, target):
            raise ValueError("输出文件不能覆盖输入字幕文件。")
        if target.exists() or target.is_symlink():
            raise ValueError(f"输出文件已存在，请选择其他目录或移除文件：{target}")

    try:
        output_directory.mkdir(parents=True, exist_ok=True)
        for group, target in zip(groups, targets, strict=True):
            write_srt(group, target)
    except OSError as error:
        raise ValueError(f"无法写入拆分后的 SRT 字幕：{error}") from error

    print(f"SRT 字幕拆分完成：{len(cues)} 条字幕，已导出 {len(targets)} 个文件。")
    for target in targets:
        print(f"已导出：{target}")
    return 0


def _merge_srt(args: argparse.Namespace) -> int:
    sources = [Path(value).expanduser() for value in args.inputs]
    output = Path(args.output).expanduser()
    if len(sources) < 2:
        raise ValueError("至少需要两份 SRT 字幕才能合并。")
    if any(source.suffix.lower() != ".srt" for source in sources):
        raise ValueError("输入字幕必须是 .srt 文件。")
    if output.suffix.lower() != ".srt":
        raise ValueError("输出字幕必须是 .srt 文件。")

    offsets = args.offsets or (0.0,) * len(sources)
    if len(offsets) != len(sources):
        raise ValueError("偏移数量必须与输入 SRT 文件数量相同。")
    if any(_paths_identify_same_file(source, output) for source in sources):
        raise ValueError("输出文件不能覆盖任何输入字幕文件。")
    if output.exists() or output.is_symlink():
        raise ValueError(f"输出文件已存在，请选择其他路径：{output}")

    parts = [(_read_subtitles(source), offset) for source, offset in zip(sources, offsets, strict=True)]
    merged = merge_srt_parts(parts)
    if not merged:
        raise ValueError("字幕偏移后没有可用字幕，请减小负偏移量或调整字幕时间。")
    rendered = serialize_srt(merged)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            stream.write(rendered)
    except FileExistsError as error:
        raise ValueError(f"输出文件已存在，请选择其他路径：{output}") from error
    except OSError as error:
        raise ValueError(f"无法写入合并后的 SRT 字幕：{error}") from error

    print(f"SRT 字幕合并完成：{len(merged)} 条字幕。")
    print(f"已导出：{output}")
    if args.preview:
        sys.stdout.write(rendered)
        if not rendered.endswith("\n"):
            sys.stdout.write("\n")
    return 0


def _subtitle_excerpt(args: argparse.Namespace) -> int:
    source = Path(args.input).expanduser()
    output = Path(args.output).expanduser()
    if source.suffix.lower() != ".srt":
        raise ValueError("输入字幕必须是 .srt 文件。")
    if output.suffix.lower() != ".srt":
        raise ValueError("输出字幕必须是 .srt 文件。")
    if _paths_identify_same_file(source, output):
        raise ValueError("输出文件不能覆盖输入字幕文件。")
    if output.exists() or output.is_symlink():
        raise ValueError(f"输出文件已存在，请选择其他路径：{output}")

    start = parse_excerpt_time(args.start, "开始时间")
    end = parse_excerpt_time(args.end, "结束时间")
    try:
        cues = read_srt(source)
    except UnicodeError as error:
        raise ValueError(f"SRT 字幕编码无效，请使用 UTF-8 编码：{source}") from error
    except OSError as error:
        raise ValueError(f"无法读取 SRT 字幕文件：{source}（{error}）") from error
    except ValueError as error:
        raise ValueError(f"SRT 字幕格式无效：{error}") from error

    excerpted = excerpt_cues(cues, start, end)
    rendered = serialize_srt(excerpted)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            stream.write(rendered)
    except FileExistsError as error:
        raise ValueError(f"输出文件已存在，请选择其他路径：{output}") from error
    except OSError as error:
        raise ValueError(f"无法写入提取后的 SRT 字幕：{error}") from error

    print(f"字幕片段导出完成：{len(excerpted)} 条字幕，片段时长 {end - start:.3f} 秒。")
    print(f"已导出：{output}")
    return 0


def _subtitle_wrap(args: argparse.Namespace) -> int:
    source = Path(args.input).expanduser()
    output = Path(args.output).expanduser()
    if source.suffix.lower() != ".srt":
        raise ValueError("输入字幕必须是 .srt 文件。")
    if output.suffix.lower() != ".srt":
        raise ValueError("输出字幕必须是 .srt 文件。")
    if _paths_identify_same_file(source, output):
        raise ValueError("输出文件不能覆盖输入字幕文件。")
    if output.exists() or output.is_symlink():
        raise ValueError(f"输出文件已存在，请选择其他路径：{output}")

    try:
        content = source.read_text(encoding="utf-8-sig")
    except UnicodeError as error:
        raise ValueError(f"SRT 字幕编码无效，请使用 UTF-8 编码：{source}") from error
    except OSError as error:
        raise ValueError(f"无法读取 SRT 字幕文件：{source}（{error}）") from error

    rewritten, split_line_count = split_long_srt_lines(content, max_chars=args.max_chars)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            stream.write(rewritten)
    except FileExistsError as error:
        raise ValueError(f"输出文件已存在，请选择其他路径：{output}") from error
    except OSError as error:
        raise ValueError(f"无法写入换行后的 SRT 字幕：{error}") from error

    print(f"字幕换行完成：拆分 {split_line_count} 行字幕正文（每行最多 {args.max_chars} 个字符）。")
    print(f"已导出：{output}")
    return 0


def _export_ass(args: argparse.Namespace) -> int:
    source = Path(args.input).expanduser()
    output = Path(args.output).expanduser()
    if source.suffix.lower() not in {".srt", ".vtt"}:
        raise ValueError("输入字幕格式仅支持 .srt 和 .vtt 文件。")
    if output.suffix.lower() != ".ass":
        raise ValueError("ASS 输出文件扩展名必须是 .ass。")
    if _paths_identify_same_file(source, output):
        raise ValueError("ASS 输出路径不能覆盖输入字幕文件。")

    cues = _read_subtitles(source)
    exported = export_ass(
        cues,
        output,
        preset=args.preset,
        font_size=args.font_size,
        position=args.position,
    )
    print(f"ASS 字幕已导出：{exported}")
    return 0


def _validate_shift_serialization(cues: list[SubtitleCue], suffix: str) -> None:
    if suffix == ".vtt":
        serialized = serialize_vtt(cues)
        restored = parse_vtt(serialized)
    else:
        serialized = serialize_srt(cues)
        restored = parse_srt(serialized)

    expected_cues = [cue for cue in cues if cue.end > 0]
    if not expected_cues:
        raise ValueError("字幕偏移后没有可写入的字幕，请减小提前量或调整字幕时间。")
    if len(restored) != len(expected_cues):
        raise ValueError("字幕平移结果无法完整序列化，请调整偏移量后重试。")
    for cue, restored_cue in zip(expected_cues, restored, strict=True):
        start_ms = max(0, round(cue.start * 1000))
        end_ms = max(start_ms + 1, round(cue.end * 1000))
        if (
            restored_cue.start != start_ms / 1000
            or restored_cue.end != end_ms / 1000
            or restored_cue.text != cue.text
        ):
            raise ValueError("字幕平移结果的时间码无法正确写入，请调整偏移量后重试。")


def _shift_subtitles_cli(args: argparse.Namespace) -> int:
    source = Path(args.input).expanduser()
    output = Path(args.output).expanduser()
    source_suffix = source.suffix.lower()
    output_suffix = output.suffix.lower()
    if source_suffix not in {".srt", ".vtt"}:
        raise ValueError("输入字幕格式仅支持 .srt 和 .vtt 文件。")
    if output_suffix not in {".srt", ".vtt"}:
        raise ValueError("输出字幕格式仅支持 .srt 和 .vtt 文件。")
    if _paths_identify_same_file(source, output):
        raise ValueError("输出字幕文件不能覆盖输入文件。")

    cues = _read_subtitles(source)
    if args.cue_range is None:
        indexes = None
    else:
        start, end = args.cue_range
        if end > len(cues):
            raise ValueError(f"字幕范围超出文件内容：文件共有 {len(cues)} 条字幕。")
        indexes = range(start - 1, end)

    offset = _subtitle_offset(args)
    shifted = shift_selected_cues(cues, offset, indexes=indexes)
    shifted_indexes = set(range(len(cues))) if indexes is None else set(indexes)
    retained = [cue for cue in shifted if cue.end > 0]
    crossing_zero_count = sum(
        shifted[index].start < 0 < shifted[index].end for index in shifted_indexes
    )
    dropped_count = sum(
        shifted[index].end <= 0 for index in shifted_indexes
    )
    print(f"输入字幕：{source}")
    print(f"输出字幕：{output}")
    print(f"字幕偏移：{offset:+.3f} 秒；共 {len(cues)} 条字幕。")
    print(f"跨越零点并从 0 秒开始：{crossing_zero_count} 条字幕。")
    print(f"完全位于零点之前并丢弃：{dropped_count} 条字幕。")
    for index, (before, after) in enumerate(zip(cues, shifted, strict=True), 1):
        state = "平移" if index - 1 in shifted_indexes else "保持不变"
        if index - 1 in shifted_indexes and after.end <= 0:
            state = "丢弃"
        print(f"\n第 {index} 条字幕（{state}）")
        print(f"调整前：{before.start:.3f}–{before.end:.3f} 秒")
        if after.end <= 0 and index - 1 in shifted_indexes:
            print(f"调整后：结束于 {after.end:.3f} 秒，字幕将丢弃")
        elif after.start < 0 < after.end and index - 1 in shifted_indexes:
            print(
                f"调整后：0.000–{after.end:.3f} 秒（开始时间截至 0 秒）"
            )
        else:
            print(f"调整后：{after.start:.3f}–{after.end:.3f} 秒")

    if args.preview_only:
        print("仅预览，未写入输出文件。")
        return 0

    if not retained:
        raise ValueError(
            f"平移后全部 {dropped_count} 条字幕都位于零点之前，未写入输出文件；"
            "请减小提前量或调整字幕时间。"
        )
    _validate_shift_serialization(shifted, output_suffix)
    written = _write_subtitles(shifted, output)
    print(f"字幕平移完成：{written}")
    return 0


def _paths_identify_same_file(left: Path, right: Path) -> bool:
    if left.resolve() == right.resolve():
        return True
    try:
        return left.samefile(right)
    except OSError:
        return False


def _replace_text(args: argparse.Namespace) -> int:
    subtitles = Path(args.subtitles).expanduser()
    output = Path(args.output).expanduser() if args.output else None
    if output is not None and _paths_identify_same_file(output, subtitles):
        raise ValueError("替换后的字幕输出路径不能覆盖导入的原字幕文件。")
    if args.yes and output is None:
        raise ValueError("使用 --yes 导出时必须指定 -o/--output。")

    cues = _read_subtitles(subtitles)
    segments = [
        {"start": cue.start, "end": cue.end, "text": cue.text}
        for cue in cues
    ]
    matches = preview_replacements(segments, args.find, args.replace_text)
    matched_indexes = {match["index"] for match in matches}
    selected_indexes = set(args.select) if args.select is not None else matched_indexes
    invalid_indexes = selected_indexes - matched_indexes
    if invalid_indexes:
        indexes = "、".join(str(index + 1) for index in sorted(invalid_indexes))
        raise ValueError(f"所选字幕序号没有命中查找内容：{indexes}")

    occurrences = sum(
        segments[match["index"]]["text"].count(args.find)
        for match in matches
    )
    print(f"查找：{args.find}；替换为：{args.replace_text}")
    print(f"共命中 {len(matches)} 条字幕，匹配文本共 {occurrences} 处。")
    for match in matches:
        cue_number = match["index"] + 1
        state = "已选" if cue_number - 1 in selected_indexes else "跳过"
        print(f"\n第 {cue_number} 条字幕 · {match['start']:.3f}–{match['end']:.3f} 秒（{state}）")
        print(f"替换前：{match['before']}")
        print(f"替换后：{match['after']}")

    if output is None or args.preview_only:
        if output is not None:
            raise ValueError("--preview-only 不能与 -o/--output 同时使用。")
        return 0
    if not matches:
        print("没有可替换的字幕，未导出文件。")
        return 0
    if not selected_indexes:
        print("没有选中要替换的字幕，未导出文件。")
        return 0

    selected_count = len(selected_indexes)
    if not args.yes:
        try:
            answer = input(f"确认替换并导出 {selected_count} 条字幕到 {output}？[y/N] ")
        except EOFError as error:
            raise ValueError("无法读取确认输入；交互式导出请在提示中确认，或使用 --yes。") from error
        if answer.strip().casefold() not in {"y", "yes"}:
            print("已取消；未导出字幕。")
            return 0

    updated, applied = apply_replacements(
        segments,
        args.find,
        args.replace_text,
        sorted(selected_indexes),
    )
    updated_cues = [
        SubtitleCue(cue.start, cue.end, updated[index]["text"])
        for index, cue in enumerate(cues)
    ]
    _write_subtitles(updated_cues, output)
    print(f"已替换 {len(applied)} 条字幕并导出新文件：{output}")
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
    cues = _read_subtitles(subtitles)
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
        subtitle_target = output_dir / f"{base}{subtitles.suffix.lower() if subtitles.suffix.lower() == '.vtt' else '.srt'}"
        resolved = {video_target.resolve(), subtitle_target.resolve()}
        if plan_output is not None and plan_output.resolve() in resolved:
            raise ValueError("片段计划文件不能与视频或字幕输出文件重名。")
        if resolved & source_paths:
            raise ValueError("输出文件不能覆盖输入视频或输入字幕。")
        if resolved & seen_targets:
            raise ValueError("片段名称产生了重复输出文件，请修改字幕章节标题。")
        seen_targets.update(resolved)
        targets.append((segment, video_target, subtitle_target))
        print(
            f"{index:02d}. {segment.title}  "
            f"{segment.start:.3f}–{segment.end:.3f} 秒 "
            f"({segment.end - segment.start:.3f} 秒)"
        )
        print(f"    视频：{video_target}")
        print(f"    字幕：{subtitle_target}")

    if plan_output is not None:
        plan_output.parent.mkdir(parents=True, exist_ok=True)
        plan_output.write_text(
            json.dumps([segment.as_dict() for segment in segments], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"片段计划已保存：{plan_output}")

    if args.dry_run:
        return 0

    for segment, video_target, subtitle_target in targets:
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
        _write_subtitles(clip_segment_cues(cues, segment), subtitle_target)
        print(f"已导出：{video_target}")
        print(f"已导出：{subtitle_target}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captioncut",
        description="在本机转换字幕格式、编辑字幕、预览双语字幕并处理视频。",
        epilog=(
            "示例：captioncut serve；"
            "captioncut subtitle-convert captions.srt -o captions.vtt；"
            "captioncut bilingual-align 主字幕.srt --secondary-subtitles 译文.srt；"
            "captioncut translate 主字幕.srt --source-language zh-CN --target-language en --review-output 翻译校对.json；"
            "captioncut highlight-reel input.mp4 -s captions.vtt --select 1,3 --padding 0.15 -o highlights.mp4 --subtitle-output highlights.vtt；"
            "captioncut subtitle-range-clip input.mp4 -s captions.srt --range 2:5 -o clip.mp4；"
            "captioncut preview input.mp4 -s captions.srt --start 3 --duration 4 -o preview.mp4；"
            "captioncut render input.mp4 -s 主字幕.srt --secondary-subtitles 译文.srt -o 双语.mp4；"
            "captioncut burn input.mp4 -s captions.vtt -o output.mp4；"
            "captioncut region-blur video.mp4 --regions regions.json -o blurred.mp4；"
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

    register_translation_commands(commands)

    lint = commands.add_parser("lint", help="检查 SRT 或 VTT 字幕并输出问题报告")
    lint.add_argument("file", metavar="文件", help="要检查的 SRT 或 VTT 字幕文件")
    lint.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="报告格式：markdown 或 json，默认 markdown",
    )
    lint.add_argument("--output", metavar="路径", help="报告输出文件；默认输出到终端")
    lint.add_argument("--max-chars", type=int, default=42, metavar="N", help="单行字幕字符上限，默认 42")
    lint_mode = lint.add_mutually_exclusive_group()
    lint_mode.add_argument(
        "--quality",
        action="store_true",
        help="改为检查时间顺序、空档、重叠和阅读速度",
    )
    lint_mode.add_argument(
        "--timeline",
        action="store_true",
        help="检查字幕时间倒序、重叠和超出媒体时长",
    )
    lint.add_argument(
        "--media-duration",
        type=_non_negative_video_duration,
        metavar="秒",
        help="视频时长秒数，仅用于 --timeline 检查",
    )
    lint.set_defaults(run=_lint)

    subtitle_convert = commands.add_parser(
        "subtitle-convert",
        help="在 SRT 与 WebVTT 字幕格式之间转换",
        description="根据输入和输出文件扩展名自动识别格式，支持 SRT 与 WebVTT 双向转换。",
    )
    subtitle_convert.add_argument("input", metavar="输入字幕", help="输入 .srt 或 .vtt 字幕文件")
    subtitle_convert.add_argument(
        "-o",
        "--output",
        required=True,
        metavar="输出字幕",
        help="输出 .srt 或 .vtt 字幕文件",
    )
    subtitle_convert.set_defaults(run=_subtitle_convert)

    subtitle_search = commands.add_parser(
        "subtitle-search",
        help="按关键词搜索 SRT 或 WebVTT 字幕",
        description="搜索字幕文本并按起始时间稳定输出原字幕序号、起止时间和命中文本。",
        add_help=False,
    )
    subtitle_search._positionals.title = "位置参数"
    subtitle_search._optionals.title = "选项"
    subtitle_search.add_argument(
        "-h", "--help", action="help", help="显示此帮助信息并退出"
    )
    subtitle_search.add_argument("file", metavar="字幕文件", help="要搜索的 SRT 或 VTT 字幕文件")
    subtitle_search.add_argument("keyword", metavar="关键词", help="要查找的中文或英文文本")
    subtitle_search.set_defaults(run=_subtitle_search)

    dialogue_clip = commands.add_parser(
        "dialogue-clip",
        add_help=False,
        help="搜索台词并导出所选匹配项的 MP4 和归零 SRT",
        description=(
            "按关键词搜索字幕，显示匹配项序号、原字幕序号、起止时间和台词原文。"
            "选择一个匹配项后导出 MP4 和时间轴归零的 SRT，前后保留时长会裁切到视频边界。"
        ),
        epilog=(
            "示例：captioncut dialogue-clip input.mp4 -s captions.srt 灯塔 "
            "--match 2 --before 0.25 --after 0.25 -o clip.mp4 --subtitle-output clip.srt"
        ),
    )
    dialogue_clip._positionals.title = "位置参数"
    dialogue_clip._optionals.title = "选项"
    dialogue_clip.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    dialogue_clip.add_argument("video", metavar="输入视频", help="输入视频文件")
    dialogue_clip.add_argument(
        "-s", "--subtitles", required=True, metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件"
    )
    dialogue_clip.add_argument("keyword", metavar="关键词", help="要查找的中文或英文台词")
    dialogue_clip.add_argument(
        "--match",
        type=_match_number,
        metavar="序号",
        help="从 1 开始的匹配项序号，按起始时间稳定排序；省略时提示输入序号",
    )
    dialogue_clip.add_argument(
        "--before",
        type=_non_negative_duration,
        default=0.0,
        metavar="秒",
        help="台词前保留的时长，必须为大于或等于 0 的有限数值，默认 0 秒",
    )
    dialogue_clip.add_argument(
        "--after",
        type=_non_negative_duration,
        default=0.0,
        metavar="秒",
        help="台词后保留的时长，必须为大于或等于 0 的有限数值，默认 0 秒",
    )
    dialogue_clip.add_argument(
        "-o", "--output", required=True, metavar="MP4文件", help="新 MP4 片段的输出路径"
    )
    dialogue_clip.add_argument(
        "--subtitle-output",
        metavar="SRT文件",
        help="归零字幕的输出路径，默认与 MP4 同目录、同名的 .srt 文件",
    )
    dialogue_clip.set_defaults(run=_dialogue_clip)

    srt_split = commands.add_parser(
        "srt-split",
        help="按字幕条数拆分 SRT 文件",
        description="按输入顺序将 SRT 字幕拆分为多个文件，并保留各条目的时间码和文本。",
    )
    srt_split.add_argument("input", metavar="输入字幕", help="输入 .srt 字幕文件")
    srt_split.add_argument(
        "--per-file",
        required=True,
        type=_positive_count,
        metavar="N",
        help="每份字幕条数，必须为正整数",
    )
    srt_split.add_argument(
        "--output-dir",
        required=True,
        metavar="目录",
        help="拆分结果的输出目录",
    )
    srt_split.set_defaults(run=_srt_split)

    merge_srt = commands.add_parser(
        "merge-srt",
        help="按时间偏移合并多份 SRT 字幕",
        description=(
            "按输入顺序读取多份 SRT，为每段应用对应的秒偏移后按时间合并；"
            "输出从 1 连续编号，不覆盖输入或已有输出文件。"
        ),
    )
    merge_srt.add_argument(
        "inputs",
        nargs="+",
        metavar="输入字幕",
        help="要合并的 .srt 文件，按指定顺序处理（至少两份）",
    )
    merge_srt.add_argument(
        "--offsets",
        type=_offset_list,
        metavar="秒,秒,...",
        help="各输入文件对应的有符号秒偏移，正数延后、负数提前；默认均为 0",
    )
    merge_srt.add_argument(
        "-o",
        "--output",
        required=True,
        metavar="输出字幕",
        help="合并后输出的 .srt 文件，不覆盖输入或已有文件",
    )
    merge_srt.add_argument(
        "--preview",
        action="store_true",
        help="导出后同时在终端显示完整 SRT 预览",
    )
    merge_srt.set_defaults(run=_merge_srt)

    subtitle_excerpt = commands.add_parser(
        "subtitle-excerpt",
        help="提取指定时间范围的 SRT 字幕并归零时间轴",
        description=(
            "提取与起止时间有正时长交集的 SRT 字幕，裁切越界部分，"
            "并将输出时间轴归零到片段起点；不覆盖输入或已有输出文件。"
        ),
    )
    subtitle_excerpt.add_argument("input", metavar="输入字幕", help="输入 .srt 字幕文件")
    subtitle_excerpt.add_argument(
        "--start",
        required=True,
        metavar="开始时间",
        help="片段开始时间：非负秒数或 SRT 时间码，例如 60 或 00:01:00,000",
    )
    subtitle_excerpt.add_argument(
        "--end",
        required=True,
        metavar="结束时间",
        help="片段结束时间：非负秒数或 SRT 时间码，必须大于开始时间",
    )
    subtitle_excerpt.add_argument(
        "-o",
        "--output",
        required=True,
        metavar="输出字幕",
        help="输出新的 .srt 字幕文件，不覆盖已有文件",
    )
    subtitle_excerpt.set_defaults(run=_subtitle_excerpt)

    subtitle_wrap = commands.add_parser(
        "subtitle-wrap",
        help="按字符数拆分过长的 SRT 字幕行",
        description=(
            "将超过指定字符数的 SRT 字幕行拆分为多行，保留各条字幕的时间码；"
            "默认每行最多 42 个字符，不覆盖输入或已有输出文件。"
        ),
    )
    subtitle_wrap.add_argument("input", metavar="输入字幕", help="输入 .srt 字幕文件")
    subtitle_wrap.add_argument(
        "-o",
        "--output",
        required=True,
        metavar="输出字幕",
        help="输出新的 .srt 字幕文件，不覆盖已有文件",
    )
    subtitle_wrap.add_argument(
        "--max-chars",
        type=_positive_char_count,
        default=42,
        metavar="N",
        help="每行最多字符数，必须为正整数，默认 42",
    )
    subtitle_wrap.set_defaults(run=_subtitle_wrap)

    subtitle_convert_batch = commands.add_parser(
        "subtitle-convert-batch",
        help="批量转换多个 SRT 或 WebVTT 字幕文件",
        description=(
            "将一个或多个 SRT 或 WebVTT 字幕文件批量转换为指定格式，"
            "并保存到输出目录。"
        ),
    )
    subtitle_convert_batch.add_argument(
        "inputs",
        nargs="+",
        metavar="输入字幕",
        help="一个或多个 .srt 或 .vtt 输入字幕文件",
    )
    subtitle_convert_batch.add_argument(
        "--format",
        required=True,
        choices=("srt", "vtt"),
        metavar="{srt,vtt}",
        help="目标字幕格式：srt 或 vtt",
    )
    subtitle_convert_batch.add_argument(
        "--output-dir",
        required=True,
        metavar="目录",
        help="批量转换结果的输出目录",
    )
    subtitle_convert_batch.set_defaults(run=_subtitle_convert_batch)

    export_ass_command = commands.add_parser(
        "export-ass",
        help="将 SRT 或 WebVTT 字幕导出为 ASS 格式",
        description="将输入的 SRT 或 WebVTT 字幕转换为 ASS 字幕文件，可选样式预设、字号和垂直位置。",
    )
    export_ass_command.add_argument("input", metavar="输入字幕", help="输入 .srt 或 .vtt 字幕文件")
    export_ass_command.add_argument("-o", "--output", required=True, metavar="ASS文件", help="输出 .ass 字幕文件")
    export_ass_command.add_argument(
        "--preset",
        choices=tuple(ASS_PRESETS),
        default="simple",
        help="ASS 样式预设：simple（简洁）、outline（描边）、safe-bottom（安全底部）；默认 simple",
    )
    export_ass_command.add_argument(
        "--font-size",
        type=_ass_font_size,
        metavar="N",
        help="字幕字号，范围 1–300；默认沿用所选预设",
    )
    export_ass_command.add_argument(
        "--position",
        type=_position,
        metavar="位置",
        help="垂直位置：bottom、center、top 或 0–100 百分比（0 顶部、100 底部）；默认沿用所选预设",
    )
    export_ass_command.set_defaults(run=_export_ass)

    shift_subtitles = commands.add_parser(
        "shift-subtitles",
        help="预览并整体平移 SRT 或 WebVTT 字幕时间轴",
        description=(
            "按相同秒数整体平移全部字幕，并逐条显示调整前后的时间；"
            "--offset 正数表示延后、负数表示提前。正常运行时写入指定输出文件，"
            "跨越零点的字幕将从 0 秒开始，完全位于零点之前的字幕将丢弃并报告数量；"
            "使用 --preview-only 时只显示预览。"
        ),
    )
    shift_subtitles.add_argument("input", metavar="输入字幕", help="输入 .srt 或 .vtt 字幕文件")
    shift_subtitles.add_argument("output", metavar="输出字幕", help="输出 .srt 或 .vtt 字幕文件")
    _add_subtitle_offset_options(shift_subtitles, required=True)
    shift_subtitles.add_argument(
        "--cue-range",
        type=_cue_range,
        metavar="START:END",
        help="只平移指定字幕序号范围（从 1 开始，首尾均包含）；默认平移全部字幕",
    )
    shift_subtitles.add_argument(
        "--preview-only",
        action="store_true",
        help="仅显示平移前后时间，不写入输出文件",
    )
    shift_subtitles.set_defaults(run=_shift_subtitles_cli)

    replace_text = commands.add_parser(
        "replace",
        aliases=("replace-text", "subtitle-replace"),
        add_help=False,
        help="预览、确认并导出 SRT 或 VTT 字幕文本替换结果",
        description=(
            "先显示命中数量和每条字幕的替换前后文本；指定 -o 后会在预览后请求确认，"
            "确认后根据输出扩展名写入新 SRT 或 VTT，不会覆盖输入文件。查找区分大小写并按原文逐字匹配；"
            "每条选中字幕中的所有匹配处都会替换。"
        ),
        epilog=(
            "示例：\n"
            "  captioncut replace captions.srt --find 剪影 --replace 剪映\n"
            "  captioncut replace captions.srt --find 剪影 --replace 剪映 -o corrected.srt\n"
            "  captioncut replace captions.srt --find 剪影 --replace 剪映 --select 1,3 -o corrected.srt --yes"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    replace_text._positionals.title = "位置参数"
    replace_text._optionals.title = "选项"
    replace_text.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    replace_text.add_argument("subtitles", metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件")
    replace_text.add_argument(
        "--find",
        required=True,
        metavar="文本",
        help="要查找的文本，区分大小写并逐字匹配；每条字幕中的所有匹配处都会替换",
    )
    replace_text.add_argument(
        "--replace",
        "--new-text",
        dest="replace_text",
        required=True,
        metavar="文本",
        help="替换后的文本",
    )
    replace_text.add_argument("-o", "--output", metavar="字幕文件", help="新 SRT 或 VTT 输出路径；根据扩展名选择格式，省略时只预览")
    replace_text.add_argument(
        "--select",
        type=_selected_indexes,
        metavar="序号列表",
        help="只替换指定命中的字幕序号，按输入 SRT 字幕序号从 1 开始（VTT 同理），逗号分隔，例如 1,3；默认选择全部命中项",
    )
    replace_text.add_argument(
        "--preview-only",
        "--dry-run",
        action="store_true",
        help="仅预览，不导出；省略 -o 时默认只预览",
    )
    replace_text.add_argument("--yes", action="store_true", help="跳过确认提示并导出；必须指定 -o/--output")
    replace_text.set_defaults(run=_replace_text)

    region_blur = commands.add_parser(
        "region-blur",
        help="按固定矩形区域打码并导出视频副本",
        description=(
            "根据 JSON 中的源画面像素坐标和生效时间模糊最多 5 个矩形区域。"
            "区域固定在画面位置，不会跟踪移动目标。"
        ),
        epilog=(
            "区域计划可以是对象数组，或包含 regions 数组的对象；每个区域包含 x、y、width、height、start、end，"
            "并可选 strength（1–50）。坐标以源视频左上角为原点，时间单位为秒。\n"
            "示例：\n"
            "  captioncut region-blur input.mp4 --regions regions.json --preview-at 1.5 --preview-output preview.jpg -o blurred.mp4"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    region_blur.add_argument("video", help="输入视频文件")
    region_blur.add_argument("--regions", required=True, metavar="JSON文件", help="模糊区域计划，最多 5 个固定矩形")
    region_blur.add_argument("-o", "--output", required=True, help="模糊视频副本的输出路径，不会修改原视频")
    region_blur.add_argument("--preview-at", type=float, metavar="秒", help="同时生成此时间点应用真实滤镜后的预览帧")
    region_blur.add_argument("--preview-output", default="打码预览.jpg", metavar="图片文件", help="预览帧输出路径，默认打码预览.jpg")
    region_blur.set_defaults(run=_region_blur)

    retime = commands.add_parser(
        "retime",
        add_help=False,
        help="用双锚点校准整轨字幕时间，可预览或导出 SRT/VTT",
        description=(
            "按原字幕与视频中的两处对应时间进行双锚点线性校准，"
            "同时修正整体偏移与时间漂移，并显示两锚点映射及整轨跨度变化；可先仅预览而不写入文件。"
            "不覆盖导入的原字幕文件。"
        ),
        epilog=(
            "全部时间单位为秒；原字幕锚点和视频锚点均须非负、有限且分别严格递增。\n"
            "任何字幕校准后开始时间小于 0 或结束时间不大于开始时间等非法区间，均拒绝导出，不裁切或丢弃。\n"
            "整体偏移时，可将两处对白分别设为相同的偏移量。\n"
            "示例：原字幕 10/110 秒 → 视频 12/122 秒，整轨按 1.1 倍线性调整：\n"
            "  captioncut retime captions.srt --source-a 10 --target-a 12 "
            "--source-b 110 --target-b 122 -o calibrated.vtt\n"
            "  captioncut retime captions.srt --source-a 10 --target-a 12 "
            "--source-b 110 --target-b 122 --preview-only"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    retime._positionals.title = "位置参数"
    retime._optionals.title = "选项"
    retime.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    retime.add_argument("subtitles", help="输入 SRT 或 VTT 字幕文件")
    retime.add_argument(
        "-o", "--output", metavar="字幕文件",
        help="新 SRT 或 VTT 输出路径，按扩展名选择格式，不能覆盖原字幕；导出时必填",
    )
    retime.add_argument(
        "--preview-only",
        action="store_true",
        help="只显示两锚点映射及整轨跨度，不写入输出文件（不能与 -o 同用）",
    )
    retime.add_argument("--source-a", type=float, required=True, metavar="秒", help="第一处对白在原字幕中的时间（秒）")
    retime.add_argument("--target-a", type=float, required=True, metavar="秒", help="第一处对白在视频中的目标时间（秒）")
    retime.add_argument("--source-b", type=float, required=True, metavar="秒", help="第二处对白在原字幕中的时间（秒），须大于 --source-a")
    retime.add_argument("--target-b", type=float, required=True, metavar="秒", help="第二处对白在视频中的目标时间（秒），须大于 --target-a")
    retime.set_defaults(run=_retime)

    highlight_reel = commands.add_parser(
        "highlight-reel",
        help="勾选字幕片段并按原顺序导出精彩合集",
        description="按字幕序号选择片段，设置统一的前后留白，自动合并重叠区间并重排 SRT 或 VTT 时间轴。",
        epilog=(
            "示例：\n"
            "  captioncut highlight-reel input.mp4 -s captions.srt --select 1,3 --padding 0.15 "
            "-o highlights.mp4 --subtitle-output highlights.vtt"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    highlight_reel.add_argument("video", help="输入视频文件")
    highlight_reel.add_argument("-s", "--subtitles", required=True, metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件")
    highlight_reel.add_argument(
        "--select",
        action="append",
        type=_selected_indexes,
        required=True,
        metavar="序号列表",
        help="要保留的字幕序号，从 1 开始，逗号分隔，例如 1,3；可重复指定",
    )
    highlight_reel.add_argument("--padding", type=_non_negative_duration, default=0.0, metavar="秒", help="每个片段前后统一增加的留白，默认 0 秒")
    highlight_reel.add_argument("-o", "--output", required=True, metavar="视频文件", help="精彩合集视频输出路径")
    highlight_reel.add_argument("--subtitle-output", "--srt-output", dest="srt_output", required=True, metavar="字幕文件", help="按合集新时间轴重排的 SRT 或 VTT 输出路径；根据扩展名选择格式")
    highlight_reel.set_defaults(run=_highlight_reel)

    subtitle_range_clip = commands.add_parser(
        "subtitle-range-clip",
        add_help=False,
        help="按连续字幕序号范围导出 MP4 片段和归零的 SRT",
        description=(
            "按输入字幕顺序从 1 开始选择连续范围，包含起止两条字幕；"
            "导出对应源时间范围的 MP4 和时间轴归零的 SRT，不覆盖输入或已有输出文件。"
        ),
        epilog=(
            "示例：captioncut subtitle-range-clip input.mp4 -s captions.srt "
            "--range 2:5 -o clip.mp4 --srt-output clip.srt"
        ),
    )
    subtitle_range_clip._positionals.title = "位置参数"
    subtitle_range_clip._optionals.title = "选项"
    subtitle_range_clip.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    subtitle_range_clip.add_argument("video", metavar="输入视频", help="输入视频文件，不会修改原视频")
    subtitle_range_clip.add_argument(
        "-s", "--subtitles", required=True, metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件"
    )
    subtitle_range_clip.add_argument(
        "--range",
        dest="cue_range",
        type=_cue_range,
        required=True,
        metavar="START:END",
        help="从 1 开始的连续字幕序号范围，包含首尾，例如 2:5；不是字幕文件中的编号",
    )
    subtitle_range_clip.add_argument(
        "-o", "--output", required=True, metavar="MP4文件", help="新 MP4 片段的输出路径"
    )
    subtitle_range_clip.add_argument(
        "--srt-output",
        "--subtitle-output",
        dest="srt_output",
        metavar="SRT文件",
        help="归零字幕的输出路径；默认与 MP4 同目录、同名的 .srt 文件",
    )
    subtitle_range_clip.set_defaults(run=_subtitle_range_clip)

    preview = commands.add_parser(
        "preview",
        help="导出带字幕的短视频预览片段",
        description="从输入视频指定时间开始，导出一段烧录字幕的短视频，便于检查字幕样式和整体时间偏移。",
        epilog=(
            "示例：\n"
            "  captioncut preview input.mp4 -s captions.srt --start 3 --duration 4 "
            "--offset 0.3 --font-size 40 --color '#FFFFFF' --position-x 50 --position-y 92 -o preview.mp4"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    preview.add_argument("video", help="输入视频文件")
    preview.add_argument("-s", "--subtitles", required=True, metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件")
    preview.add_argument("-o", "--output", required=True, metavar="MP4文件", help="预览视频的输出路径")
    preview.add_argument("--start", type=_non_negative_duration, default=0, metavar="秒", help="预览片段在源视频中的起点，默认 0 秒")
    preview.add_argument("--duration", type=_positive_duration, default=3, metavar="秒", help="预览片段时长，默认 3 秒")
    _add_subtitle_offset_options(preview)
    preview.add_argument("--font-size", type=int, default=40, metavar="N", help="字幕字号，范围 8–200，默认 40")
    preview.add_argument("--color", type=_subtitle_color, metavar="#RRGGBB", help="字幕颜色，默认 #FFFFFF")
    preview.add_argument("--position-x", type=_percentage, metavar="百分比", help="水平位置，0 为左侧、100 为右侧，默认 50")
    preview.add_argument("--position-y", type=_percentage, metavar="百分比", help="垂直位置，0 为顶部、100 为底部，默认 92")
    preview.set_defaults(run=_preview)

    render = commands.add_parser("render", help="按片段范围裁剪视频并烧录字幕")
    render.add_argument("video", help="输入视频文件")
    render.add_argument("-s", "--subtitles", required=True, metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件")
    render.add_argument("-o", "--output", required=True, help="输出视频文件")
    render.add_argument("--subtitle-output", "--srt-output", dest="srt_output", metavar="字幕文件", help="可选，输出裁剪并换算时间后的 SRT 或 VTT 文件；根据扩展名选择格式")
    render.add_argument("--start", type=float, help="裁剪起点，单位为秒，默认从头开始")
    render.add_argument("--end", type=float, help="裁剪终点，单位为秒，默认直到结尾")
    _add_subtitle_offset_options(render)
    _add_render_style_options(render)
    _add_bilingual_options(render)
    render.set_defaults(run=_render)

    burn = commands.add_parser("burn", help="将 SRT 或 VTT 字幕烧录进完整视频")
    burn.add_argument("video", help="输入视频文件")
    burn.add_argument("-s", "--subtitles", required=True, metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件")
    burn.add_argument("-o", "--output", required=True, metavar="视频文件", help="烧录字幕后的视频输出路径")
    _add_render_style_options(burn)
    burn.set_defaults(run=_burn)

    bilingual_align = commands.add_parser(
        "bilingual-align",
        help="检查或修正两份 SRT 或 VTT 的时间对应关系，并可导出合并字幕",
        description=(
            "按字幕时间重叠自动匹配两种语言，显示尚未匹配的片段；"
            "可用 --pair 修正匹配，并用 --subtitle-output（旧别名 --srt-output）导出合并字幕，"
            "或用 --overlap-output 按正时长重叠将第二语言字幕投影到主字幕时间轴并导出 SRT 或 VTT。"
            "序号从 1 开始。"
        ),
    )
    bilingual_align.add_argument("subtitles", metavar="主字幕", help="主字幕 SRT 或 VTT 文件")
    _add_bilingual_options(bilingual_align, required=True)
    bilingual_outputs = bilingual_align.add_mutually_exclusive_group()
    bilingual_outputs.add_argument("--subtitle-output", "--srt-output", dest="srt_output", metavar="合并字幕", help="可选，导出当前显示模式的 SRT 或 VTT；根据扩展名选择格式")
    bilingual_outputs.add_argument("--overlap-output", metavar="投影字幕", help="可选，按正时长重叠投影辅助字幕，并导出 SRT 或 VTT")
    bilingual_align.set_defaults(run=_bilingual_align)

    chapters = commands.add_parser("chapters", help="按字幕章节或时间点切分视频并批量导出")
    chapters.add_argument("video", help="输入视频文件")
    chapters.add_argument("-s", "--subtitles", required=True, metavar="字幕文件", help="输入 SRT 或 VTT 字幕文件")
    chapters.add_argument("-o", "--output", required=True, help="片段视频与字幕的输出目录")
    chapter_source = chapters.add_mutually_exclusive_group(required=True)
    chapter_source.add_argument(
        "--chapters",
        action="store_true",
        help="根据字幕中的章节标题切分，默认识别“第X章/节”和 Chapter N",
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
    crop.add_argument("-s", "--subtitles", metavar="字幕文件", help="可选，输入 SRT 或 VTT 字幕并烧录到最终画幅")
    crop.add_argument("--start", type=float, help="可选，裁剪起点，单位为秒")
    crop.add_argument("--end", type=float, help="可选，裁剪终点，单位为秒")
    _add_subtitle_offset_options(crop)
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

    duck = commands.add_parser(
        "audio-duck",
        help="旁白出现时自动压低背景音，并试听或导出成片",
        description="旁白轨道作为压缩器控制信号，其余音轨作为背景音；恢复时长控制说话结束后的平滑恢复速度。",
        epilog=(
            "示例：\n"
            "  captioncut audio-duck input.mp4 --list-tracks\n"
            "  captioncut audio-duck input.mp4 --voice-track 0 --amount-db 18 --recovery 0.6 --preview -o preview.m4a\n"
            "  captioncut audio-duck input.mp4 --voice-track 0 --amount-db 18 --recovery 0.6 -o ducked.mp4"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    duck.add_argument("video", help="包含旁白和背景音音轨的输入视频")
    duck.add_argument("-o", "--output", help="试听输出 .m4a，或自动压低成片 .mp4")
    duck.add_argument("--voice-track", type=int, default=0, help="旁白音轨序号，从 0 开始，默认 0")
    duck.add_argument("--amount-db", type=float, default=12, help="背景压低幅度，0 到 30 dB，默认 12")
    duck.add_argument("--recovery", dest="recovery_seconds", type=float, default=0.6, help="说话结束后的恢复时长，0.05 到 9 秒，默认 0.6")
    duck.add_argument("--start", type=float, help="可选，处理片段起点（秒）")
    duck.add_argument("--end", type=float, help="可选，处理片段终点（秒）")
    duck.add_argument("--preview", action="store_true", help="仅生成应用当前参数的音频试听，不导出视频")
    duck.add_argument("--list-tracks", action="store_true", help="列出输入视频的音轨序号、编码和标签")
    duck.set_defaults(run=_audio_duck)

    silence = commands.add_parser(
        "silence-cut",
        help="检测长静音、编辑剪除计划并导出紧凑视频",
        description=(
            "分析视频真实音轨中的长静音。先用 --plan-output 和 --dry-run 保存可编辑计划，"
            "前后保留时长默认各 0.15 秒。将不想剪掉的区间设为 remove=false，"
            "再用 --segments 和 -o 导出。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  captioncut silence-cut input.mp4 --min-duration 1.5 --noise-db -35 --keep-before 0.2 --keep-after 0.3 --plan-output plan.json --dry-run\n"
            "  # 在 plan.json 中把要保留的区间改为 \"remove\": false\n"
            "  captioncut silence-cut input.mp4 --segments plan.json -o compact.mp4"
        ),
    )
    silence.add_argument("video", help="含音轨的输入视频文件")
    silence.add_argument("-o", "--output", help="剪除所选静音后的 MP4 输出路径")
    plan_source = silence.add_mutually_exclusive_group()
    plan_source.add_argument("--segments", metavar="JSON文件", help="载入已编辑的静音计划；每段的 remove=false 表示保留")
    plan_source.add_argument("--plan-output", metavar="JSON文件", help="保存包含 start、end、remove 的可编辑静音计划")
    silence.add_argument("--noise-db", type=float, default=-35, help="低于此音量阈值即视为静音，范围 -100 到 0 dB，默认 -35")
    silence.add_argument("--min-duration", type=float, default=1.0, help="静音区间的最短时长（秒），默认 1")
    silence.add_argument(
        "--keep-before",
        type=_non_negative_duration,
        default=0.15,
        help="每段静音开始处保留的时长（秒），默认 0.15；仅用于自动检测生成计划",
    )
    silence.add_argument(
        "--keep-after",
        type=_non_negative_duration,
        default=0.15,
        help="每段静音结束处保留的时长（秒），默认 0.15；仅用于自动检测生成计划",
    )
    silence.add_argument("--dry-run", action="store_true", help="只检测并显示计划，不导出视频")
    silence.set_defaults(run=_silence_plan)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (OSError, ValueError, IndexError, VideoError, AudioExportError, MontageError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
