"""按字幕章节或时间点组织视频片段。"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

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

    def as_dict(self) -> dict[str, float | str]:
        """返回网页工作台使用的片段结构。"""

        return {"name": self.title, "start": self.start, "end": self.end}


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
        if cue.start >= start and cue.text.strip():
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
    for index, (start, end) in enumerate(pairwise(ordered), 1):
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
    for start, end in pairwise(boundaries):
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


def detect_chapter_markers(cues: Iterable[SubtitleCue]) -> list[dict[str, float | str]]:
    """提取字幕中的章节标题及其起始时间。"""

    markers = []
    for cue in sorted(cues, key=lambda item: item.start):
        first_line = cue.text.strip().splitlines()[0].strip()
        if _DEFAULT_CHAPTER_PATTERN.search(first_line):
            markers.append({"start": cue.start, "name": first_line[:80]})
    return markers


def _marker_segments(
    cues: Iterable[SubtitleCue], duration: float, markers: Iterable[object]
) -> list[Segment]:
    cue_list = sorted(cues, key=lambda cue: cue.start)
    marker_by_start: dict[float, str] = {}
    for index, marker in enumerate(markers, 1):
        if isinstance(marker, Mapping):
            start = marker.get("start")
            title = marker.get("name", marker.get("title", ""))
        else:
            try:
                start, title = marker
            except (TypeError, ValueError) as error:
                raise ValueError(f"第 {index} 个章节时间点格式无效。") from error
        try:
            start_value = float(start)
        except (TypeError, ValueError) as error:
            raise ValueError(f"第 {index} 个章节时间点必须是数字。") from error
        if not math.isfinite(start_value) or start_value < 0 or start_value > duration:
            raise ValueError("章节时间点必须在视频时长范围内。")
        marker_title = str(title).strip() or _cue_title(cue_list, start_value, f"片段 {index:02d}")
        marker_by_start[start_value] = marker_title[:80]

    boundaries = sorted({0.0, duration, *marker_by_start})
    segments = []
    current_title = _cue_title(cue_list, 0, "片头")
    for start, end in pairwise(boundaries):
        current_title = marker_by_start.get(start, current_title)
        if end > start:
            segments.append(Segment(current_title, start, end))
    return segments


def generate_segments(
    cues: Iterable[SubtitleCue],
    duration: float,
    markers: Iterable[object] | None = None,
) -> list[Segment]:
    """按章节标题或用户指定时间点生成连续视频片段。"""

    if markers is None:
        return segments_from_chapters(cues, duration)
    return _marker_segments(cues, _duration_value(duration), markers)


def normalize_segments(values: object, duration: float) -> list[Segment]:
    """校验网页提交的片段名称及时间范围。"""

    duration = _duration_value(duration)
    if not isinstance(values, list) or not values:
        raise ValueError("至少需要一个待导出的片段。")
    segments = []
    for index, value in enumerate(values, 1):
        if not isinstance(value, Mapping):
            raise ValueError(f"第 {index} 个片段格式无效。")
        raw_title = value.get("name", value.get("title", ""))
        title = "" if raw_title is None else str(raw_title).strip()
        if not title:
            raise ValueError(f"第 {index} 个片段名称不能为空。")
        try:
            segment = Segment(title, value["start"], value["end"])
        except KeyError as error:
            raise ValueError(f"第 {index} 个片段缺少起止时间。") from error
        except (TypeError, ValueError) as error:
            raise ValueError(f"第 {index} 个片段起止时间无效。") from error
        if segment.end > duration + 0.001:
            raise ValueError(f"第 {index} 个片段终点超过视频时长 {duration:.3f} 秒。")
        segments.append(segment)
    return segments


def _segment_filename(title: str) -> str:
    name = re.sub(r"[^\w.-]+", "_", title, flags=re.UNICODE).strip("._")
    name = name.encode("utf-8")[:180].decode("utf-8", errors="ignore").strip("._")
    return name or "片段"


def export_segments(
    video: str | Path,
    segments: Iterable[Segment],
    cues: Iterable[SubtitleCue],
    output_dir: str | Path,
    *,
    style: Mapping[str, object] | None = None,
) -> list[dict[str, float | str]]:
    """使用现有 FFmpeg 渲染器导出片段视频及对应 SRT。"""

    from ..subtitles import write_srt
    from ..video.render import render_video

    source = Path(video)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    cue_list = list(cues)
    results = []
    used_names: set[str] = set()
    for index, segment in enumerate(segments, 1):
        base = _segment_filename(segment.title)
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
            start=segment.start,
            end=segment.end,
            style=style,
        )
        write_srt(clip_segment_cues(cue_list, segment), subtitle_target)
        results.append({
            "video": str(video_target),
            "subtitle": str(subtitle_target),
            "start": segment.start,
            "end": segment.end,
        })
    return results


__all__ = [
    "Segment",
    "clip_segment_cues",
    "detect_chapter_markers",
    "edit_segment",
    "export_segments",
    "generate_segments",
    "normalize_segments",
    "segments_from_chapters",
    "segments_from_points",
    "sort_segments",
]
