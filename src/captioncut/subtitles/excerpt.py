"""提取指定时间范围的 SRT 字幕并归零时间轴。"""

from __future__ import annotations

import math
from collections.abc import Iterable

from .srt import SubtitleCue, _time_to_seconds, clip_cues


def parse_excerpt_time(value: object, label: str) -> float:
    """解析非负有限秒数或 SRT 时间码，并提供带字段名称的错误。"""

    message = f"{label}必须是非负有限秒数或标准 SRT 时间码（HH:MM:SS,mmm）。"
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(message)

    try:
        if isinstance(value, str):
            normalized = value.strip()
            seconds = _time_to_seconds(normalized) if ":" in normalized else float(normalized)
        else:
            seconds = float(value)
    except (OverflowError, TypeError, ValueError) as error:
        raise ValueError(message) from error
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(message)
    return seconds


def excerpt_cues(
    cues: Iterable[SubtitleCue], start: float, end: float
) -> list[SubtitleCue]:
    """保留与所选范围有正时长交集的字幕，裁切边界并相对起点归零。"""

    start = parse_excerpt_time(start, "开始时间")
    end = parse_excerpt_time(end, "结束时间")
    if end <= start:
        raise ValueError("结束时间必须大于开始时间。")

    excerpted = clip_cues(cues, start, end)
    if not excerpted:
        raise ValueError("所选时间范围内没有具有正时长交集的字幕，请调整开始或结束时间。")
    return excerpted
