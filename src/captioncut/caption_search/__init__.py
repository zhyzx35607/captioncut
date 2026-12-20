"""按关键词检索字幕条目。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def search_captions(
    segments: Sequence[dict[str, Any]], query: str
) -> list[dict[str, Any]]:
    """返回包含关键词的字幕及其原始条目索引。"""

    keyword = query.strip().casefold()
    if not keyword:
        return []

    matches = [
        {
            "index": index,
            "start": segment["start"],
            "end": segment["end"],
            "text": segment["text"],
        }
        for index, segment in enumerate(segments)
        if keyword in str(segment.get("text", "")).casefold()
    ]
    return sorted(matches, key=lambda match: match["start"])


__all__ = ["search_captions"]
