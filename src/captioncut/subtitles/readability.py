"""SRT subtitle line wrapping for readability."""

from __future__ import annotations

import re


_LINE_ENDING = re.compile(r"\r\n|\r|\n")


def _line_records(content: str) -> list[tuple[str, str]]:
    parts = _LINE_ENDING.split(content)
    endings = _LINE_ENDING.findall(content)
    return [
        (parts[index], endings[index] if index < len(endings) else "")
        for index in range(len(parts))
    ]


def _wrap_line(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]

    wrapped = []
    start = 0
    while len(text) - start > max_chars:
        limit = start + max_chars
        split_at = limit
        for index in range(limit - 1, start, -1):
            if text[index].isspace():
                split_at = index + 1
                break
        wrapped.append(text[start:split_at])
        start = split_at
    wrapped.append(text[start:])
    return wrapped


def split_long_srt_lines(content: str, max_chars: int = 42) -> tuple[str, int]:
    """Wrap overlong SRT body lines and return output plus the split-line count.

    Cue indices, timing lines, existing body line breaks, and all source text are
    preserved. The count is the number of original body lines that were wrapped.
    """

    if not isinstance(content, str):
        raise TypeError("SRT 内容必须是字符串。")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int):
        raise TypeError("最大字幕字符数必须是整数。")
    if max_chars <= 0:
        raise ValueError("最大字幕字符数必须是正整数。")

    records = _line_records(content)
    default_ending = next(iter(_LINE_ENDING.findall(content)), "\n")
    result: list[str] = []
    block: list[tuple[str, str]] = []
    split_count = 0

    def append_block() -> None:
        nonlocal split_count
        if not block:
            return

        timing_index = next(
            (index for index, (line, _) in enumerate(block) if "-->" in line),
            None,
        )
        if timing_index is None:
            result.extend(line + ending for line, ending in block)
            return

        result.extend(line + ending for line, ending in block[: timing_index + 1])
        for line, ending in block[timing_index + 1 :]:
            chunks = _wrap_line(line, max_chars)
            if len(chunks) > 1:
                split_count += 1
            for chunk_index, chunk in enumerate(chunks):
                if chunk_index < len(chunks) - 1:
                    result.append(chunk + (ending or default_ending))
                else:
                    result.append(chunk + ending)

    for line, ending in records:
        if line.strip():
            block.append((line, ending))
            continue
        append_block()
        block.clear()
        result.append(line + ending)
    append_block()

    return "".join(result), split_count
