"""导出字幕选段对应的视频片段和重置时间轴的 SRT。"""

from __future__ import annotations

import math
import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from contextlib import ExitStack
from pathlib import Path

from ..caption_search import search_captions
from ..subtitle_chapters import Segment
from ..subtitles import SubtitleCue, clip_cues, read_srt, read_vtt, write_srt
from ..video.render import ffprobe_duration, render_video


def clip_quote_cues(
    cues: Iterable[SubtitleCue], start: float, end: float
) -> list[SubtitleCue]:
    """截取与片段相交的字幕，并将时间轴重置到片段起点。"""

    return clip_cues(cues, start, end)


def _filename(title: str) -> str:
    name = re.sub(r"[^\w.-]+", "_", title, flags=re.UNICODE).strip("._")
    name = name.encode("utf-8")[:180].decode("utf-8", errors="ignore").strip("._")
    return name or "片段"


def export_quote_clips(
    video: str | Path,
    clips: Iterable[Segment],
    cues: Iterable[SubtitleCue],
    output_dir: str | Path,
    *,
    style: Mapping[str, object] | None = None,
) -> list[dict[str, float | str]]:
    """逐段导出 MP4 和对应 SRT，片段时间使用源视频时间轴。"""

    source = Path(video)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    cue_list = list(cues)
    results: list[dict[str, float | str]] = []
    used_names: set[str] = set()

    for clip in clips:
        base = _filename(clip.title)
        name = base
        occurrence = 2
        while name in used_names:
            name = f"{base}_{occurrence}"
            occurrence += 1
        used_names.add(name)

        video_target = destination / f"{name}.mp4"
        subtitle_target = destination / f"{name}.srt"
        render_video(
            source,
            cue_list,
            video_target,
            start=clip.start,
            end=clip.end,
            style=style,
        )
        write_srt(clip_quote_cues(cue_list, clip.start, clip.end), subtitle_target)
        results.append(
            {
                "video": str(video_target),
                "subtitle": str(subtitle_target),
                "start": clip.start,
                "end": clip.end,
            }
        )

    return results


def _same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def _validate_output_paths(
    source: Path,
    subtitle_source: Path,
    video_target: Path,
    subtitle_target: Path,
) -> None:
    for target in (video_target, subtitle_target):
        if any(_same_file(target, original) for original in (source, subtitle_source)):
            raise ValueError("输出文件不能覆盖源视频或源字幕。")
        if target.exists() or target.is_symlink():
            raise ValueError("输出路径已存在，请使用新的文件路径。")
    if _same_file(video_target, subtitle_target):
        raise ValueError("视频与字幕输出路径不能指向同一文件。")


def _temporary_output(target: Path, suffix: str, cleanup: ExitStack) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=".captioncut-", suffix=target.suffix or suffix, dir=target.parent
    )
    temporary = Path(name)
    cleanup.callback(temporary.unlink, missing_ok=True)
    os.close(descriptor)
    return temporary


def _publish_output_pair(outputs: tuple[tuple[Path, Path], ...]) -> None:
    installed: list[Path] = []
    try:
        for temporary, target in outputs:
            os.link(temporary, target)
            installed.append(target)
    except BaseException:
        for target in reversed(installed):
            target.unlink(missing_ok=True)
        raise


def export_subtitle_range_clip(
    video: str | Path,
    subtitle_path: str | Path,
    first_cue: int,
    last_cue: int,
    output_video: str | Path,
    output_srt: str | Path,
) -> dict[str, float | str]:
    """按 SRT/VTT 中从 1 开始的闭区间位置，导出新视频和归零 SRT。"""

    if (
        isinstance(first_cue, bool)
        or isinstance(last_cue, bool)
        or not isinstance(first_cue, int)
        or not isinstance(last_cue, int)
    ):
        raise TypeError("字幕序号必须是整数。")
    if first_cue < 1 or last_cue < first_cue:
        raise ValueError("字幕序号范围无效，须满足 1 ≤ 起始序号 ≤ 结束序号。")

    source = Path(video)
    subtitle_source = Path(subtitle_path)
    cues = (
        read_vtt(subtitle_source)
        if subtitle_source.suffix.lower() == ".vtt"
        else read_srt(subtitle_source)
    )
    if last_cue > len(cues):
        raise ValueError("字幕序号超出可用字幕范围。")
    selected = cues[first_cue - 1 : last_cue]
    start, end = selected[0].start, selected[-1].end
    clipped = clip_quote_cues(selected, start, end)
    video_target = Path(output_video)
    subtitle_target = Path(output_srt)
    _validate_output_paths(source, subtitle_source, video_target, subtitle_target)

    with ExitStack() as cleanup:
        temporary_video = _temporary_output(video_target, ".mp4", cleanup)
        temporary_srt = _temporary_output(subtitle_target, ".srt", cleanup)
        render_video(source, selected, temporary_video, start=start, end=end)
        write_srt(clipped, temporary_srt)
        _publish_output_pair(
            ((temporary_video, video_target), (temporary_srt, subtitle_target))
        )

    return {
        "video": str(video_target),
        "subtitle": str(subtitle_target),
        "start": start,
        "end": end,
    }


def _read_dialogue_subtitles(path: Path) -> list[SubtitleCue]:
    """读取用于台词搜索导出的 SRT 或 WebVTT 字幕。"""

    suffix = path.suffix.lower()
    if suffix == ".vtt":
        cues = read_vtt(path)
    elif suffix == ".srt":
        cues = read_srt(path)
    else:
        raise ValueError("字幕文件必须是 .srt 或 .vtt 文件。")
    if not cues:
        raise ValueError("字幕文件没有可用的字幕内容。")
    return cues


def _nonnegative_seconds(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{label}必须是数字。")
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{label}必须是数字。") from error
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"{label}必须是大于或等于 0 的有限数值。")
    return seconds


def export_dialogue_clip(
    video: str | Path,
    subtitle_path: str | Path,
    query: str,
    output_video: str | Path,
    output_srt: str | Path,
    *,
    match_number: int,
    before: float = 0.0,
    after: float = 0.0,
    cues: Iterable[SubtitleCue] | None = None,
) -> dict[str, object]:
    """搜索字幕，扩展所选台词的时间范围并导出 MP4 和归零 SRT。

    ``match_number`` 从 1 开始，对应按开始时间排序的搜索结果，相同开始时间
    保持原字幕顺序。所选字幕须与视频有交集，前后扩展范围限制在视频时长内。
    导出的 SRT 包含范围内所有相交字幕，时间以片段起点归零。
    传入 ``cues`` 可复用展示搜索结果时的字幕快照。
    """

    if not isinstance(query, str):
        raise TypeError("搜索关键词必须是字符串。")
    if not query.strip():
        raise ValueError("搜索关键词不能为空。")
    if isinstance(match_number, bool) or not isinstance(match_number, int):
        raise TypeError("匹配序号必须是整数。")
    before_seconds = _nonnegative_seconds(before, "片段前保留时长")
    after_seconds = _nonnegative_seconds(after, "片段后保留时长")

    source = Path(video)
    subtitle_source = Path(subtitle_path)
    cue_list = _read_dialogue_subtitles(subtitle_source) if cues is None else list(cues)
    matches = search_captions(
        [{"start": cue.start, "end": cue.end, "text": cue.text} for cue in cue_list],
        query,
    )
    if not matches:
        raise ValueError(f"未找到包含“{query}”的字幕。")
    if match_number < 1 or match_number > len(matches):
        raise ValueError(f"匹配序号必须在 1 到 {len(matches)} 之间。")

    match = matches[match_number - 1]
    video_target = Path(output_video)
    subtitle_target = Path(output_srt)
    _validate_output_paths(source, subtitle_source, video_target, subtitle_target)

    duration = float(ffprobe_duration(source))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("视频时长必须是大于 0 秒的有限数值。")
    match_start, match_end = float(match["start"]), float(match["end"])
    if min(duration, match_end) <= max(0.0, match_start):
        raise ValueError("匹配字幕不在视频时长范围内。")
    start = max(0.0, match_start - before_seconds)
    end = min(duration, match_end + after_seconds)

    clipped = clip_quote_cues(cue_list, start, end)
    if not clipped:
        raise ValueError("扩展区间内没有可用字幕。")

    with ExitStack() as cleanup:
        temporary_video = _temporary_output(video_target, ".mp4", cleanup)
        temporary_srt = _temporary_output(subtitle_target, ".srt", cleanup)
        render_video(source, cue_list, temporary_video, start=start, end=end)
        write_srt(clipped, temporary_srt)
        _publish_output_pair(
            ((temporary_video, video_target), (temporary_srt, subtitle_target))
        )

    return {
        "video": str(video_target),
        "subtitle": str(subtitle_target),
        "start": start,
        "end": end,
        "match": match,
        "match_number": match_number,
        "match_count": len(matches),
    }


__all__ = [
    "Segment",
    "clip_quote_cues",
    "export_dialogue_clip",
    "export_quote_clips",
    "export_subtitle_range_clip",
]
