from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class _Cue:
    subtitle_index: int
    line_number: int
    start: int
    end: int
    text: str
    time_range: str


_SRT_TIMING = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:[ \t]+.*)?$")
_VTT_TIMING = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:[ \t]+.*)?$")
_SRT_TIMESTAMP = re.compile(
    r"^(?P<hours>\d+):(?P<minutes>\d{2}):(?P<seconds>\d{2})[,.](?P<millis>\d{3})$"
)
_VTT_TIMESTAMP = re.compile(
    r"^(?:(?P<hours>\d{2,}):)?(?P<minutes>\d{2}):(?P<seconds>\d{2})\.(?P<millis>\d{3})$"
)


def _timestamp_millis(value: str, subtitle_format: str, line_number: int) -> int:
    pattern = _SRT_TIMESTAMP if subtitle_format == "srt" else _VTT_TIMESTAMP
    match = pattern.fullmatch(value)
    if match is None:
        raise ValueError(f"字幕文件格式错误：第 {line_number} 行时间码无效。")
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"字幕文件格式错误：第 {line_number} 行时间码无效。")
    hours = int(match.group("hours") or 0)
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + int(match.group("millis"))


def _blocks(lines: list[str], start: int = 0) -> list[list[tuple[int, str]]]:
    result: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    for line_number in range(start, len(lines)):
        value = lines[line_number]
        if value.strip():
            current.append((line_number + 1, value))
        elif current:
            result.append(current)
            current = []
    if current:
        result.append(current)
    return result


def _parse_timing_line(
    line: str, line_number: int, subtitle_format: str
) -> tuple[int, int, str]:
    timing_pattern = _SRT_TIMING if subtitle_format == "srt" else _VTT_TIMING
    match = timing_pattern.fullmatch(line)
    if match is None:
        raise ValueError(f"字幕文件格式错误：第 {line_number} 行时间范围无效。")
    start_label, end_label = match.groups()
    start = _timestamp_millis(start_label, subtitle_format, line_number)
    end = _timestamp_millis(end_label, subtitle_format, line_number)
    return start, end, f"{start_label} --> {end_label}"


def _parse_srt(content: str) -> list[_Cue]:
    normalized = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    cues: list[_Cue] = []
    for block in _blocks(normalized.split("\n")):
        timing_index = 0 if "-->" in block[0][1] else 1
        if timing_index >= len(block):
            raise ValueError(f"字幕文件格式错误：第 {block[0][0]} 行字幕缺少时间范围。")
        line_number, timing_line = block[timing_index]
        start, end, time_range = _parse_timing_line(timing_line, line_number, "srt")
        text = "\n".join(value for _, value in block[timing_index + 1 :]).strip()
        cues.append(
            _Cue(len(cues) + 1, line_number, start, end, text, time_range)
        )
    return cues


def _parse_vtt(content: str) -> list[_Cue]:
    normalized = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or re.fullmatch(r"WEBVTT(?:[ \t].*)?", lines[0]) is None:
        raise ValueError("字幕文件格式错误：WebVTT 文件必须以 WEBVTT 标头开头。")

    header_end = next(
        (index for index in range(1, len(lines)) if not lines[index].strip()),
        len(lines),
    )
    for index in range(1, header_end):
        if "-->" in lines[index]:
            raise ValueError(f"字幕文件格式错误：第 {index + 1} 行标头无效。")

    cues: list[_Cue] = []
    for block in _blocks(lines, header_end + 1):
        first_line = block[0][1].strip()
        if first_line == "NOTE" or first_line.startswith("NOTE ") or first_line.startswith("NOTE\t"):
            continue
        if first_line in {"STYLE", "REGION"}:
            continue
        timing_index = 0 if "-->" in block[0][1] else 1
        if timing_index >= len(block):
            raise ValueError(f"字幕文件格式错误：第 {block[0][0]} 行字幕缺少时间范围。")
        line_number, timing_line = block[timing_index]
        start, end, time_range = _parse_timing_line(timing_line, line_number, "vtt")
        text = "\n".join(value for _, value in block[timing_index + 1 :]).strip()
        cues.append(
            _Cue(len(cues) + 1, line_number, start, end, text, time_range)
        )
    return cues


def _issue(
    cue: _Cue, issue_type: str, message: str, suggestion: str
) -> dict[str, Any]:
    return {
        "subtitle_index": cue.subtitle_index,
        "line_number": cue.line_number,
        "time_range": cue.time_range,
        "text": cue.text,
        "issue_type": issue_type,
        "message": message,
        "suggestion": suggestion,
    }


def lint_subtitle_file(path: str | Path, max_chars: int = 42) -> dict[str, Any]:
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 0:
        raise ValueError("最大字幕字符数必须是非负整数。")
    try:
        source_path = Path(path)
    except (TypeError, ValueError):
        raise ValueError("字幕文件路径无效。") from None

    subtitle_format = source_path.suffix.lower().lstrip(".")
    if subtitle_format not in {"srt", "vtt"}:
        raise ValueError("不支持的字幕格式：仅支持 .srt 和 .vtt 文件。")
    try:
        content = source_path.read_text(encoding="utf-8-sig")
    except UnicodeError:
        raise ValueError("字幕文件编码无效：请使用 UTF-8 编码。") from None
    except OSError:
        raise ValueError(f"字幕文件无法读取：{source_path}") from None

    cues = _parse_srt(content) if subtitle_format == "srt" else _parse_vtt(content)
    issues: list[dict[str, Any]] = []
    for cue in cues:
        if cue.end <= cue.start:
            issues.append(
                _issue(
                    cue,
                    "inverted_timing",
                    f"第 {cue.subtitle_index} 条字幕的结束时间不晚于开始时间。",
                    "调整结束时间，使其晚于开始时间。",
                )
            )
        if not cue.text:
            issues.append(
                _issue(
                    cue,
                    "empty_text",
                    f"第 {cue.subtitle_index} 条字幕没有文本内容。",
                    "补充字幕文本，或删除空字幕条目。",
                )
            )
        elif any(len(line) > max_chars for line in cue.text.splitlines()):
            issues.append(
                _issue(
                    cue,
                    "overlong_text",
                    f"第 {cue.subtitle_index} 条字幕包含超过 {max_chars} 个字符的文本行。",
                    f"将每行字幕精简至不超过 {max_chars} 个字符。",
                )
            )

    valid_cues = [cue for cue in cues if cue.end > cue.start]
    for earlier_index, earlier in enumerate(valid_cues):
        for later in valid_cues[earlier_index + 1 :]:
            if max(earlier.start, later.start) < min(earlier.end, later.end):
                issues.append(
                    _issue(
                        later,
                        "overlap",
                        f"第 {later.subtitle_index} 条字幕与第 {earlier.subtitle_index} 条字幕时间重叠。",
                        "调整字幕时间范围，避免与其他字幕同时显示。",
                    )
                )

    return {
        "source": str(source_path),
        "format": subtitle_format,
        "max_chars": max_chars,
        "issue_count": len(issues),
        "issues": issues,
    }


def render_markdown(report: dict[str, Any]) -> str:
    rows = [
        "# 字幕检查报告",
        "",
        f"- 文件：{report['source']}",
        f"- 格式：{report['format']}",
        f"- 每行字符上限：{report['max_chars']}",
        f"- 问题数量：{report['issue_count']}",
        "",
        "| 字幕序号 | 源码行号 | 时间范围 | 字幕文本 | 问题类型 | 问题描述 | 建议 |",
        "| ---: | ---: | --- | --- | --- | --- | --- |",
    ]
    for issue in report["issues"]:
        values = (
            issue["subtitle_index"],
            issue["line_number"],
            issue["time_range"],
            issue["text"],
            issue["issue_type"],
            issue["message"],
            issue["suggestion"],
        )
        escaped = [str(value).replace("|", "\\|").replace("\n", "<br>") for value in values]
        rows.append("| " + " | ".join(escaped) + " |")
    return "\n".join(rows)


def render_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)
