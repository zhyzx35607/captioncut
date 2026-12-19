"""合并多个字幕分段。"""

from __future__ import annotations

from collections.abc import Iterable

from .srt import SubtitleCue, shift_cues


def merge_srt_parts(
    parts: Iterable[tuple[Iterable[SubtitleCue], float]],
) -> list[SubtitleCue]:
    """按给定顺序平移并合并字幕分段，最终按时间稳定排序。"""

    merged: list[SubtitleCue] = []
    has_parts = False
    for cues, offset_seconds in parts:
        has_parts = True
        source = list(cues)
        shifted = shift_cues(source, offset_seconds)
        if not source:
            raise ValueError("字幕分段不能为空。")
        merged.extend(shifted)

    if not has_parts:
        raise ValueError("字幕分段列表不能为空。")

    def timeline_key(cue: SubtitleCue) -> tuple[int, int]:
        start_ms = max(0, round(cue.start * 1000))
        end_ms = max(start_ms + 1, round(cue.end * 1000))
        return start_ms, end_ms

    return sorted(merged, key=timeline_key)
