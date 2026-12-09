"""按字幕标题或时间点组织、预览和导出视频片段。"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..subtitles import SubtitleCue, clip_cues, write_srt
from ..video.render import VideoError, render_video

__all__ = [
    "ChapterSegment",
    "detect_chapter_markers",
    "generate_segments",
    "normalize_segments",
    "export_segments",
]


@dataclass(frozen=True, slots=True)
class ChapterSegment:
    """一个视频片段；时间使用原视频时间轴，单位为秒。"""

    name: str
    start: float
    end: float

    def __post_init__(self) -> None:
        name = " ".join(str(self.name).split()).strip()
        start = float(self.start)
        end = float(self.end)
        if not name:
            raise ValueError("片段名称不能为空。")
        if not math.isfinite(start) or start < 0:
            raise ValueError("片段起点必须是非负有限数值。")
        if not math.isfinite(end) or end <= start:
            raise ValueError("片段终点必须大于起点。")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)

    def as_dict(self) -> dict[str, str | float]:
        return {"name": self.name, "start": self.start, "end": self.end}


_CHAPTER_TITLE = re.compile(
    r"^(?:第\s*[零〇一二三四五六七八九十百千万\d]+\s*[章节集回部](?:\s*[:：、.．-]?\s*\S.*)?|"
    r"[零〇一二三四五六七八九十百千万\d]+\s*[、.．]\s*\S+|"
    r"(?:chapter|part|episode|ep)\s*[-:#]?\s*[0-9ivxlcdm]+(?:\s+(?:[-:.：、]\s*)?\S.*)?|"
    r"(?:序章|尾声|片头|片尾|前言|结语))\s*$",
    re.IGNORECASE,
)


def _value(item: object, key: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)


def _title(item: object) -> str:
    value = _value(item, "name") or _value(item, "text") or ""
    # Chapter headings are normally a single cue; use its first non-empty line
    # so multiline dialogue does not become an unwieldy output filename.
    return " ".join(str(value).splitlines()[0].split()) if str(value).strip() else ""


def detect_chapter_markers(cues: Iterable[object]) -> list[dict[str, str | float]]:
    """从字幕中找常见中英文章节标题，返回带原始时间点和名称的标记。"""

    markers: list[dict[str, str | float]] = []
    for cue in cues:
        text = _title(cue)
        if not text or _CHAPTER_TITLE.fullmatch(text) is None:
            continue
        try:
            start = float(_value(cue, "start"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(start) and start >= 0:
            markers.append({"start": start, "name": text})
    return sorted(markers, key=lambda marker: float(marker["start"]))


def _markers(values: Iterable[object], duration: float) -> list[tuple[float, str]]:
    result: list[tuple[float, str]] = []
    for index, item in enumerate(values, 1):
        try:
            start = float(item if isinstance(item, (int, float)) else _value(item, "start", _value(item, "time")))
        except (TypeError, ValueError) as error:
            raise ValueError(f"第 {index} 个章节时间点无效。") from error
        name = _title(item) or f"第{index}段"
        if not math.isfinite(start) or start < 0 or start >= duration:
            raise ValueError(f"第 {index} 个章节时间点必须位于视频范围内。")
        result.append((start, name))
    result.sort(key=lambda marker: marker[0])
    for previous, current in zip(result, result[1:]):
        if current[0] - previous[0] < 0.001:
            raise ValueError("章节时间点不能重复或相隔不足 1 毫秒。")
    return result


def generate_segments(
    cues: Iterable[object],
    duration: float,
    markers: Iterable[object] | None = None,
) -> list[ChapterSegment]:
    """根据章节字幕或用户指定时间点生成完整覆盖视频的片段。

    ``markers`` 未提供时，自动识别“第 1 章”、“Chapter 1”等标题；
    提供时每项可以是 ``{start, name}``、``{time, name}`` 或字幕条目。
    若第一个标记晚于 0 秒，会额外生成名为“片头”的开场片段。
    """

    try:
        duration = float(duration)
    except (TypeError, ValueError) as error:
        raise ValueError("视频时长必须是正数。") from error
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("视频时长必须是正数。")
    selected = _markers(detect_chapter_markers(cues) if markers is None else markers, duration)
    if not selected:
        raise ValueError("没有找到章节标题，请先选择字幕时间点。")

    boundaries = [(start, name) for start, name in selected]
    segments: list[ChapterSegment] = []
    if boundaries[0][0] > 0:
        segments.append(ChapterSegment("片头", 0, boundaries[0][0]))
    for index, (start, name) in enumerate(boundaries):
        end = boundaries[index + 1][0] if index + 1 < len(boundaries) else duration
        segments.append(ChapterSegment(name, start, end))
    return segments


def normalize_segments(values: Iterable[object], duration: float) -> list[ChapterSegment]:
    """验证网页或 CLI 传入的片段，同时确保边界不超出视频。"""

    duration = float(duration)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("视频时长必须是正数。")
    normalized: list[ChapterSegment] = []
    for index, item in enumerate(values, 1):
        try:
            segment = ChapterSegment(
                str(_value(item, "name", _value(item, "title", ""))),
                _value(item, "start"),
                _value(item, "end"),
            )
        except (TypeError, ValueError) as error:
            raise ValueError(f"第 {index} 个片段无效：{error}") from error
        if segment.end > duration + 0.001:
            raise ValueError(f"第 {index} 个片段超出视频时长。")
        normalized.append(segment)
    if not normalized:
        raise ValueError("至少需要一个视频片段。")
    return normalized


def _safe_stem(value: str) -> str:
    stem = re.sub(r"[^\w.()\-\u4e00-\u9fff]+", "_", value, flags=re.UNICODE).strip("._ ")
    return stem[:100] or "片段"


def export_segments(
    video: str | Path,
    segments: Iterable[object],
    subtitles: Iterable[object],
    output_dir: str | Path,
    *,
    burn_subtitles: bool = False,
    style: Mapping[str, object] | None = None,
) -> list[dict[str, str | float]]:
    """批量导出各片段视频和相对时间轴归零的 SRT 文件。

    视频编码通过既有 ``render_video``/FFmpeg 流程完成；同名字幕会按
    片段时间裁剪，并将起点归零。成功时返回每组文件的名称和路径。
    """

    source = Path(video)
    output = Path(output_dir)
    if not source.is_file():
        raise VideoError(f"视频文件不存在：{source}")
    duration_seconds = _probe_duration(source)
    items = normalize_segments(segments, duration_seconds)
    cues = [
        cue if isinstance(cue, SubtitleCue) else SubtitleCue(
            _value(cue, "start"), _value(cue, "end"), _value(cue, "text")
        )
        for cue in subtitles
    ]
    output.mkdir(parents=True, exist_ok=True)

    reserved: set[str] = set()
    targets: list[tuple[ChapterSegment, Path, Path]] = []
    for segment in items:
        stem = _safe_stem(segment.name)
        candidate = stem
        number = 2
        while candidate.casefold() in reserved:
            candidate = f"{stem}_{number}"
            number += 1
        reserved.add(candidate.casefold())
        # render_video writes H.264/AAC, so MP4 also works when the source is
        # WebM, whose container does not support those codecs.
        video_target = output / f"{candidate}.mp4"
        srt_target = output / f"{candidate}.srt"
        if video_target.resolve() == source.resolve() or srt_target.resolve() == source.resolve():
            raise ValueError("片段输出路径不能覆盖输入视频。")
        targets.append((segment, video_target, srt_target))

    # Validate every output before starting FFmpeg so obvious path errors do
    # not leave a partially completed batch.
    for _, video_target, srt_target in targets:
        if video_target.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
            raise ValueError("批量视频输出需要使用支持的容器扩展名。")
        if video_target.resolve() == srt_target.resolve():
            raise ValueError("视频与字幕输出路径冲突。")

    results: list[dict[str, str | float]] = []
    for segment, video_target, srt_target in targets:
        render_video(
            source,
            cues,
            video_target,
            start=segment.start,
            end=segment.end,
            burn_subtitles=burn_subtitles,
            style=style,
        )
        write_srt(clip_cues(cues, segment.start, segment.end), srt_target)
        results.append({
            "name": segment.name,
            "start": segment.start,
            "end": segment.end,
            "video": str(video_target),
            "subtitle": str(srt_target),
        })
    return results


def _probe_duration(video: Path) -> float:
    # Keep probing behind the established rendering implementation's helper;
    # the public ffprobe function validates the source and reports clear errors.
    from ..video.render import ffprobe_duration

    return ffprobe_duration(video)
