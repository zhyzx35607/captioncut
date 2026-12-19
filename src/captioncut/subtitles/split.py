"""字幕条目分组工具。"""

from __future__ import annotations

from collections.abc import Iterable

from .srt import SubtitleCue


def split_cues_by_count(
    cues: Iterable[SubtitleCue], cues_per_file: int
) -> list[list[SubtitleCue]]:
    """按每份条目数连续拆分字幕，不更改条目内容或顺序。"""

    if not isinstance(cues_per_file, int) or isinstance(cues_per_file, bool):
        raise TypeError("每份字幕条目数必须是整数。")
    if cues_per_file <= 0:
        raise ValueError("每份字幕条目数必须是正整数。")

    source = list(cues)
    return [
        source[index : index + cues_per_file]
        for index in range(0, len(source), cues_per_file)
    ]
