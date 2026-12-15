"""WebVTT 字幕读写。"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from .srt import SubtitleCue, _seconds_to_milliseconds


_TIMING = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:[ \t]+.*)?$")
_TIMECODE = re.compile(
    r"^(?:(?P<hours>\d{2,}):)?(?P<minutes>\d{2}):"
    r"(?P<seconds>\d{2})\.(?P<millis>\d{3})$"
)


def _time_to_seconds(value: str) -> float:
    match = _TIMECODE.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"无效的 WebVTT 时间码：{value}")
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"无效的 WebVTT 时间码：{value}")
    return (
        int(match.group("hours") or 0) * 3600
        + minutes * 60
        + seconds
        + int(match.group("millis")) / 1000
    )


def _blocks(lines: list[str], start: int) -> list[list[str]]:
    result: list[list[str]] = []
    current: list[str] = []
    for line in lines[start:]:
        if line.strip():
            current.append(line)
        elif current:
            result.append(current)
            current = []
    if current:
        result.append(current)
    return result


def parse_vtt(content: str) -> list[SubtitleCue]:
    """解析 WebVTT 文本，支持 BOM、可选 cue 标识和多行字幕。"""

    normalized = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or re.fullmatch(r"WEBVTT(?:[ \t].*)?", lines[0]) is None:
        raise ValueError("WebVTT 文件必须以 WEBVTT 标头开头。")

    header_end = next(
        (index for index in range(1, len(lines)) if not lines[index].strip()),
        len(lines),
    )
    for index in range(1, header_end):
        if "-->" in lines[index]:
            raise ValueError(f"无效的 WebVTT 标头：{lines[index]}")

    cues: list[SubtitleCue] = []
    for block in _blocks(lines, header_end + 1):
        first_line = block[0].strip()
        is_metadata = (
            first_line == "NOTE"
            or first_line.startswith("NOTE ")
            or first_line.startswith("NOTE\t")
            or first_line in {"STYLE", "REGION"}
        )
        has_identifier_timing = len(block) > 1 and _TIMING.fullmatch(block[1]) is not None
        if is_metadata and not has_identifier_timing:
            continue

        timing_index = 0 if _TIMING.fullmatch(block[0]) is not None else 1
        if timing_index >= len(block):
            raise ValueError("WebVTT cue 缺少时间范围。")
        match = _TIMING.fullmatch(block[timing_index])
        if match is None:
            raise ValueError(f"无效的 WebVTT 时间范围：{block[timing_index]}")
        start = _time_to_seconds(match.group(1))
        end = _time_to_seconds(match.group(2))
        text = "\n".join(block[timing_index + 1 :]).strip()
        if not text:
            raise ValueError("WebVTT cue 缺少字幕内容。")
        cues.append(SubtitleCue(start, end, text))
    return cues


def read_vtt(path: str | Path) -> list[SubtitleCue]:
    """读取 UTF-8 或 UTF-8 BOM 编码的 WebVTT 文件。"""

    return parse_vtt(Path(path).read_text(encoding="utf-8-sig"))


def _milliseconds_to_time(total_millis: int) -> str:
    total_millis = max(0, total_millis)
    hours, remainder = divmod(total_millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def serialize_vtt(cues: Iterable[SubtitleCue]) -> str:
    """将字幕序列序列化为标准 WebVTT 文本。"""

    blocks = []
    for cue in cues:
        if cue.end <= 0:
            continue
        start = _seconds_to_milliseconds(max(0.0, cue.start))
        end = max(start + 1, _seconds_to_milliseconds(cue.end))
        blocks.append(
            f"{_milliseconds_to_time(start)} --> {_milliseconds_to_time(end)}\n"
            f"{cue.text.strip()}"
        )
    return "WEBVTT\n\n" + "\n\n".join(blocks) + ("\n" if blocks else "")


def write_vtt(cues: Iterable[SubtitleCue], path: str | Path) -> Path:
    """写出 WebVTT 文件并返回目标路径。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(serialize_vtt(cues), encoding="utf-8")
    return target
