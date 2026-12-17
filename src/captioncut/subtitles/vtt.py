"""WebVTT 字幕读写。"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from .srt import SubtitleCue, _seconds_to_milliseconds


_TIMING = re.compile(
    r"^(?P<start>\S+)[ \t]+-->[ \t]+(?P<end>\S+)"
    r"(?:[ \t]+(?P<settings>.*))?$"
)
_TIMECODE = re.compile(
    r"^(?:(?P<hours>\d{2,}):)?(?P<minutes>\d{2}):"
    r"(?P<seconds>\d{2})\.(?P<millis>\d{3})$"
)
_TIMESTAMP_LIKE = re.compile(
    r"^\d+:\d+(?::\d*)?(?:[.,]\d*)?(?=$|[ \t]|[-=])"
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


def _blocks(lines: list[str], start: int) -> list[list[tuple[int, str]]]:
    result: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    for line_number, line in enumerate(lines[start:], start=start + 1):
        if line.strip():
            current.append((line_number, line))
        elif current:
            result.append(current)
            current = []
    if current:
        result.append(current)
    return result


def _is_note_block(line: str) -> bool:
    return line == "NOTE" or line.startswith(("NOTE ", "NOTE\t"))


def _is_metadata_block(line: str) -> bool:
    return _is_note_block(line) or line in {"STYLE", "REGION"}


def _is_timing_candidate(line: str) -> bool:
    return "-->" in line or _TIMESTAMP_LIKE.match(line) is not None


def _cue_error(
    cue_number: int,
    line_number: int,
    message: str,
    identifier: str | None = None,
) -> ValueError:
    cue_label = f"WebVTT 字幕块 {cue_number}"
    if identifier:
        cue_label += f"（标识符 {identifier!r}）"
    return ValueError(f"{cue_label}，第 {line_number} 行：{message}")


def parse_vtt(content: str) -> list[SubtitleCue]:
    """解析 WebVTT 文本，支持 BOM、cue 标识、元数据和多行字幕。"""

    normalized = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or re.fullmatch(r"WEBVTT(?:[ \t].*)?", lines[0]) is None:
        raise ValueError("WebVTT 文件必须以 WEBVTT 标头开头（第 1 行）。")

    header_end = next(
        (index for index in range(1, len(lines)) if not lines[index].strip()),
        len(lines),
    )
    for index in range(1, header_end):
        if "-->" in lines[index]:
            raise ValueError(
                f"WebVTT 标头第 {index + 1} 行无效：{lines[index]!r}"
            )

    cues: list[SubtitleCue] = []
    for block in _blocks(lines, header_end + 1):
        first_line_number, first_line = block[0]
        identifier: str | None = None
        timing_index = 0

        if len(block) > 1 and _is_timing_candidate(block[1][1]):
            identifier = first_line
            timing_index = 1
        elif _TIMING.fullmatch(first_line) is None and not _is_timing_candidate(first_line):
            if _is_metadata_block(first_line):
                continue
            if len(block) == 1:
                raise _cue_error(
                    len(cues) + 1,
                    first_line_number,
                    "缺少时间行",
                    first_line,
                )
            identifier = first_line
            timing_index = 1

        timing_line_number, timing_line = block[timing_index]
        match = _TIMING.fullmatch(timing_line)
        cue_number = len(cues) + 1
        if match is None:
            raise _cue_error(
                cue_number,
                timing_line_number,
                f"时间行无效：{timing_line!r}",
                identifier,
            )
        if identifier is not None and "-->" in identifier:
            raise _cue_error(
                cue_number,
                first_line_number,
                "字幕标识符不能包含“-->”",
                identifier,
            )

        try:
            start = _time_to_seconds(match.group("start"))
            end = _time_to_seconds(match.group("end"))
        except ValueError as error:
            raise _cue_error(
                cue_number,
                timing_line_number,
                str(error),
                identifier,
            ) from error
        if end <= start:
            raise _cue_error(
                cue_number,
                timing_line_number,
                "结束时间必须晚于开始时间",
                identifier,
            )

        text = "\n".join(line for _, line in block[timing_index + 1 :]).strip()
        if not text:
            raise _cue_error(
                cue_number,
                timing_line_number,
                "缺少字幕文本",
                identifier,
            )
        cues.append(SubtitleCue(start, end, text, source_line=timing_line_number))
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
