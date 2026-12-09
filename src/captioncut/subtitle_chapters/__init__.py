"""按字幕章节或时间点组织视频片段。"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..subtitles import SubtitleCue, clip_cues


@dataclass(slots=True)
class Segment:
    """视频片段，时间使用源视频时间轴，单位为秒。"""

    title: str
    start: float
    end: float

    def __post_init__(self) -> None:
        self.title = str(self.title).strip()
        self.start = float(self.start)
        self.end = float(self.end)
        if not self.title:
            raise ValueError("片段名称不能为空。")
        if not math.isfinite(self.start) or not math.isfinite(self.end):
            raise ValueError("片段时间必须是有限数值。")
        if self.start < 0 or self.end <= self.start:
            raise ValueError("片段终点必须大于非负的起点。")


_DEFAULT_CHAPTER_PATTERN = re.compile(
    r"^\s*(?:(?:第[零〇一二三四五六七八九十百\d]+[章节篇部])|"
    r"(?:chapter\s*\d+)|(?:【章节】|章节))\s*[:：、.．-]?\s*(.*)$",
    re.IGNORECASE,
)


def _duration_value(duration: float) -> float:
    value = float(duration)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("视频时长必须是大于零的有限数值。")
    return value


def _cue_title(cues: Iterable[SubtitleCue], start: float, fallback: str) -> str:
    for cue in cues:
        if cue.end > start and cue.text.strip():
            return cue.text.strip().splitlines()[0].strip()[:80] or fallback
    return fallback


def segments_from_points(
    cues: Iterable[SubtitleCue], duration: float, points: Iterable[float]
) -> list[Segment]:
    """按指定切分点生成连续片段，自动补齐视频起点与终点。

    切分点可乱序传入，重复点会合并。片段名称优先取起点之后最近的字幕首行。
    """

    duration = _duration_value(duration)
    cue_list = sorted(cues, key=lambda cue: cue.start)
    boundaries = {0.0, duration}
    for point in points:
        value = float(point)
        if not math.isfinite(value) or value < 0 or value > duration:
            raise ValueError("切分时间必须在视频时长范围内。")
        boundaries.add(value)

    ordered = sorted(boundaries)
    segments = []
    for index, (start, end) in enumerate(zip(ordered, ordered[1:]), 1):
        if end <= start:
            continue
        fallback = f"片段 {index:02d}"
        segments.append(Segment(_cue_title(cue_list, start, fallback), start, end))
    return segments


def segments_from_chapters(
    cues: Iterable[SubtitleCue],
    duration: float,
    pattern: str | re.Pattern[str] | None = None,
) -> list[Segment]:
    """从常见中英文字幕章节标题生成片段，可传入自定义正则表达式。"""

    duration = _duration_value(duration)
    cue_list = sorted(cues, key=lambda cue: cue.start)
    if pattern is None:
        chapter_pattern = _DEFAULT_CHAPTER_PATTERN
    elif isinstance(pattern, str):
        chapter_pattern = re.compile(pattern, re.IGNORECASE)
    else:
        chapter_pattern = pattern
    chapters: list[tuple[float, str]] = []
    for cue in cue_list:
        if cue.start >= duration:
            continue
        first_line = cue.text.strip().splitlines()[0].strip()
        match = chapter_pattern.search(first_line)
        if match is None:
            continue
        if pattern is None:
            title = first_line
        else:
            title = (match.groupdict().get("title") or "").strip() or first_line
        chapters.append((cue.start, title[:80]))

    if not chapters:
        raise ValueError("字幕中没有识别到章节标题，请指定切分时间点或自定义章节正则。")

    # 相同时间的多个标题只保留字幕顺序中的最后一个。
    chapter_by_start = {start: title for start, title in chapters}
    boundaries = sorted({0.0, duration, *chapter_by_start})
    segments = []
    chapter_index = 0
    current_title = "片头"
    for start, end in zip(boundaries, boundaries[1:]):
        while chapter_index < len(boundaries) and boundaries[chapter_index] <= start:
            chapter_start = boundaries[chapter_index]
            current_title = chapter_by_start.get(chapter_start, current_title)
            chapter_index += 1
        if end <= start:
            continue
        segments.append(Segment(current_title, start, end))
    return segments


def edit_segment(
    segment: Segment,
    *,
    title: str | None = None,
    start: float | None = None,
    end: float | None = None,
) -> Segment:
    """返回编辑后的片段，仍由 Segment 校验名称与时间范围。"""

    return Segment(
        segment.title if title is None else title,
        segment.start if start is None else start,
        segment.end if end is None else end,
    )


def sort_segments(segments: Iterable[Segment]) -> list[Segment]:
    """按源视频时间排序片段。"""

    return sorted(segments, key=lambda segment: (segment.start, segment.end, segment.title))


def clip_segment_cues(
    cues: Iterable[SubtitleCue], segment: Segment
) -> list[SubtitleCue]:
    """提取与片段相交的字幕，并将时间轴重置到片段起点。"""

    return clip_cues(cues, segment.start, segment.end)


__all__ = [
    "Segment",
    "clip_segment_cues",
    "edit_segment",
    "segments_from_chapters",
    "segments_from_points",
    "sort_segments",
]
