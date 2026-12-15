"""按用户选择的字幕条目批量替换文本。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def preview_replacements(
    segments: Sequence[dict[str, Any]], find: str, replace: str
) -> list[dict[str, Any]]:
    """返回每条命中字幕的索引、时间和替换前后内容。"""

    if not isinstance(find, str):
        raise TypeError("查找内容必须是文本")
    if not find:
        raise ValueError("查找内容不能为空")
    if not isinstance(replace, str):
        raise TypeError("替换内容必须是文本")

    matches = []
    for index, segment in enumerate(segments):
        text = segment.get("text")
        if not isinstance(text, str):
            raise TypeError(f"第 {index + 1} 条字幕文本必须是文本")
        if find not in text:
            continue
        matches.append(
            {
                "index": index,
                "start": segment["start"],
                "end": segment["end"],
                "before": text,
                "after": text.replace(find, replace),
            }
        )

    return matches


def apply_replacements(
    segments: Sequence[dict[str, Any]],
    find: str,
    replace: str,
    selected_indices: Sequence[int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """只修改选中的命中字幕，并返回新字幕列表与实际修改项。"""

    matches = preview_replacements(segments, find, replace)
    selected = set()
    for index in selected_indices:
        if isinstance(index, bool) or not isinstance(index, int):
            raise TypeError("所选字幕序号必须是整数")
        if not 0 <= index < len(segments):
            raise ValueError("所选字幕序号超出范围")
        selected.add(index)

    updated = [dict(segment) for segment in segments]
    applied = []
    for match in matches:
        if match["index"] not in selected:
            continue
        updated[match["index"]]["text"] = match["after"]
        applied.append(match)
    return updated, applied


__all__ = ["apply_replacements", "preview_replacements"]
