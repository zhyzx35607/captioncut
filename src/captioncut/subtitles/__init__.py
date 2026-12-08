"""SRT 读写及字幕时间轴操作。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(slots=True)
class SubtitleCue:
    """一条字幕及其在视频中的时间范围，单位为秒。"""

    start: float
    end: float
    text: str

    def __post_init__(self) -> None:
        self.start = max(0.0, float(self.start))
        self.end = max(self.start, float(self.end))
        self.text = str(self.text).strip()


_TIMECODE = re.compile(
    r"^(?P<hours>\d+):(?P<minutes>\d{2}):(?P<seconds>\d{2})[,.](?P<millis>\d{1,3})$"
)
_TIMING_LINE = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:\s+.*)?$")


def _time_to_seconds(value: str) -> float:
    match = _TIMECODE.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"无效的字幕时间码：{value}")
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    if minutes > 59 or seconds > 59:
        raise ValueError(f"无效的字幕时间码：{value}")
    milliseconds = match.group("millis").ljust(3, "0")
    return (
        int(match.group("hours")) * 3600
        + minutes * 60
        + seconds
        + int(milliseconds) / 1000
    )


def _seconds_to_time(value: float) -> str:
    total_millis = max(0, round(float(value) * 1000))
    hours, remainder = divmod(total_millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def read_srt(path: str | os.PathLike[str]) -> list[SubtitleCue]:
    """读取 UTF-8 SRT，支持 BOM、逗号或小数点毫秒和多行字幕。"""

    content = Path(path).read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", content.replace("\r\n", "\n").strip())
    cues: list[SubtitleCue] = []
    for block in blocks:
        lines = block.splitlines()
        timing_index = next(
            (index for index, line in enumerate(lines) if "-->" in line), None
        )
        if timing_index is None:
            continue
        timing = _TIMING_LINE.fullmatch(lines[timing_index])
        if timing is None:
            raise ValueError(f"无效的字幕时间范围：{lines[timing_index]}")
        start = _time_to_seconds(timing.group(1))
        end = _time_to_seconds(timing.group(2))
        if end <= start:
            raise ValueError("字幕结束时间必须晚于开始时间。")
        text = "\n".join(lines[timing_index + 1 :]).strip()
        if text:
            cues.append(SubtitleCue(start, end, text))
    return cues


def write_srt(
    cues: Iterable[SubtitleCue], path: str | os.PathLike[str]
) -> Path:
    """将字幕写成 UTF-8 SRT 文件并返回目标路径。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    blocks = [
        f"{index}\n{_seconds_to_time(cue.start)} --> {_seconds_to_time(cue.end)}\n{cue.text}"
        for index, cue in enumerate(cues, 1)
        if cue.text
    ]
    target.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")
    return target


def shift_cues(cues: Iterable[SubtitleCue], offset: float) -> list[SubtitleCue]:
    """整体调整字幕时间，偏移后落在零点以前的部分会被裁到零点。"""

    offset = float(offset)
    shifted: list[SubtitleCue] = []
    for cue in cues:
        start = max(0.0, cue.start + offset)
        end = max(0.0, cue.end + offset)
        if end > start and cue.text:
            shifted.append(SubtitleCue(start, end, cue.text))
    return shifted


def clip_cues(
    cues: Iterable[SubtitleCue], start: float, end: float | None = None
) -> list[SubtitleCue]:
    """裁剪字幕并将可见部分平移到以零秒开始的片段时间轴。"""

    start = float(start)
    end = float(end) if end is not None else None
    if start < 0:
        raise ValueError("裁剪起点不能小于 0。")
    if end is not None and end <= start:
        raise ValueError("裁剪终点必须大于起点。")

    clipped: list[SubtitleCue] = []
    for cue in cues:
        cue_start = max(cue.start, start)
        cue_end = min(cue.end, end) if end is not None else cue.end
        if cue_end > cue_start and cue.text:
            clipped.append(
                SubtitleCue(cue_start - start, cue_end - start, cue.text)
            )
    return clipped


__all__ = ["SubtitleCue", "clip_cues", "read_srt", "shift_cues", "write_srt"]
