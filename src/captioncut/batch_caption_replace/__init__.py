"""按用户选择的字幕条目批量替换文本。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def preview_replacements(
    segments: Sequence[dict[str, Any]], find: str, replace: str
) -> list[dict[str, Any]]:
    """返回每条命中字幕的索引、时间和替换前后内容。"""

    if not find:
        raise ValueError("查找内容不能为空")
    return [
        {
            "index": index,
            "start": segment["start"],
            "end": segment["end"],
            "before": segment["text"],
            "after": segment["text"].replace(find, replace),
        }
        for index, segment in enumerate(segments)
        if find in segment["text"]
    ]


def apply_replacements(
    segments: Sequence[dict[str, Any]],
    find: str,
    replace: str,
    selected_indices: Sequence[int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """只修改选中的命中字幕，并返回新字幕列表与实际修改项。"""

    matches = preview_replacements(segments, find, replace)
    selected = set(selected_indices)
    updated = [dict(segment) for segment in segments]
    applied = []
    for match in matches:
        if match["index"] not in selected:
            continue
        updated[match["index"]]["text"] = match["after"]
        applied.append(match)
    return updated, applied


__all__ = ["apply_replacements", "preview_replacements"]
