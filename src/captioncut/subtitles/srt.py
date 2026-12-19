"""SRT 字幕读写与时间轴变换。"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class SubtitleCue:
    """一条字幕及其视频时间范围，单位为秒。"""

    start: float
    end: float
    text: str
    source_line: int | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        self.start = float(self.start)
        self.end = float(self.end)
        self.text = str(self.text).strip()
        if not math.isfinite(self.start) or not math.isfinite(self.end):
            raise ValueError("字幕时间必须是有限数值。")
        if self.end <= self.start:
            raise ValueError("字幕结束时间必须大于开始时间。")
        if not self.text:
            raise ValueError("字幕内容不能为空。")


@dataclass(frozen=True, slots=True)
class CueShiftResult:
    """字幕整体平移结果及跨零裁切、移除条目数。"""

    cues: list[SubtitleCue]
    clipped_count: int
    removed_count: int


_TIMECODE = re.compile(
    r"^(?P<hours>\d{1,}):(?P<minutes>\d{2}):(?P<seconds>\d{2})[,.](?P<millis>\d{3})$"
)
_TIMING = re.compile(r"^\s*(.*?)\s+-->\s+(.*?)\s*$")


def _time_to_seconds(value: str) -> float:
    match = _TIMECODE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"无效的字幕时间码：{value}")
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"无效的字幕时间码：{value}")
    return (
        int(match.group("hours")) * 3600
        + minutes * 60
        + seconds
        + int(match.group("millis")) / 1000
    )


def _milliseconds_to_time(total_millis: int) -> str:
    total_millis = max(0, total_millis)
    hours, remainder = divmod(total_millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _seconds_to_milliseconds(value: float) -> int:
    return max(0, round(float(value) * 1000))


def parse_srt(content: str) -> list[SubtitleCue]:
    """解析 SRT 文本，支持 BOM、无编号条目及多行字幕。"""

    normalized = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        return []
    cues: list[SubtitleCue] = []
    blocks: list[list[tuple[int, str]]] = []
    block: list[tuple[int, str]] = []
    for line_number, line in enumerate(normalized.splitlines(), start=1):
        if line.strip():
            block.append((line_number, line))
        elif block:
            blocks.append(block)
            block = []
    if block:
        blocks.append(block)

    for block in blocks:
        if not block:
            continue
        timing_index = 0 if "-->" in block[0][1] else 1
        if timing_index >= len(block):
            raise ValueError("SRT 条目缺少时间范围。")
        timing_line_number, timing_line = block[timing_index]
        match = _TIMING.fullmatch(timing_line)
        if match is None:
            raise ValueError(f"无效的 SRT 时间范围：{timing_line}")
        start = _time_to_seconds(match.group(1))
        # SRT 可在结束时间后附加位置或样式设置，只解析时间码。
        end_text = match.group(2).split(maxsplit=1)[0]
        end = _time_to_seconds(end_text)
        text = "\n".join(line for _, line in block[timing_index + 1 :]).strip()
        if not text:
            raise ValueError("SRT 条目缺少字幕内容。")
        cues.append(SubtitleCue(start, end, text, source_line=timing_line_number))
    return cues


def read_srt(path: str | Path) -> list[SubtitleCue]:
    """读取 UTF-8 或 UTF-8 BOM 编码的 SRT 文件。"""

    return parse_srt(Path(path).read_text(encoding="utf-8-sig"))


def serialize_srt(cues: Iterable[SubtitleCue]) -> str:
    """将字幕序列序列化为标准 UTF-8 SRT 文本。

    SRT 时间码不能表示零秒之前的时间，因此跨过零点的字幕从 0 秒开始，
    完全位于零点之前的字幕不写入文件。
    """

    blocks = []
    for cue in cues:
        if cue.end <= 0:
            continue
        start = _seconds_to_milliseconds(max(0.0, cue.start))
        end = max(start + 1, _seconds_to_milliseconds(cue.end))
        index = len(blocks) + 1
        blocks.append(
            f"{index}\n{_milliseconds_to_time(start)} --> {_milliseconds_to_time(end)}\n{cue.text.strip()}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def write_srt(cues: Iterable[SubtitleCue], path: str | Path) -> Path:
    """写出 SRT 文件并返回目标路径。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(serialize_srt(cues), encoding="utf-8")
    return target


def shift_cues(cues: Iterable[SubtitleCue], offset: float) -> list[SubtitleCue]:
    """以相同秒数平移整轨字幕，保留零点之前的内部时间。

    完全位于零点之前的条目会被丢弃。跨过零点的条目保留负开始时间，
    以便平移过程不改变其持续时间和相对时间位置。写入 SRT 时再从 0 秒开始。
    """

    return shift_cues_with_stats(cues, offset).cues


def shift_cues_with_stats(
    cues: Iterable[SubtitleCue], offset: float
) -> CueShiftResult:
    """平移整轨字幕，并统计跨过零点和完全移出时间轴的条目。

    跨零条目仍保留负开始时间；序列化为 SRT 时会裁切到 0 秒。完全位于
    零点之前的条目不返回，并计入 ``removed_count``。结果保持输入顺序。
    """

    offset = float(offset)
    if not math.isfinite(offset):
        raise ValueError("字幕偏移必须是有限数值。")
    shifted = []
    clipped_count = 0
    removed_count = 0
    for cue in cues:
        start = cue.start + offset
        end = cue.end + offset
        if end <= 0:
            removed_count += 1
            continue
        if start < 0:
            clipped_count += 1
        shifted.append(SubtitleCue(start, end, cue.text))
    return CueShiftResult(shifted, clipped_count, removed_count)


def shift_selected_cues(
    cues: Iterable[SubtitleCue],
    offset: float,
    indexes: Iterable[int] | None = None,
) -> list[SubtitleCue]:
    """平移指定字幕条目，索引从 0 开始；未指定索引时平移全部条目。"""

    offset = float(offset)
    if not math.isfinite(offset):
        raise ValueError("字幕偏移必须是有限数值。")

    source = list(cues)
    selected = set(range(len(source))) if indexes is None else set()
    if indexes is not None:
        for index in indexes:
            if not isinstance(index, int) or isinstance(index, bool):
                raise TypeError("字幕条目索引必须是整数。")
            if index < 0 or index >= len(source):
                raise IndexError("字幕条目索引超出范围。")
            if index in selected:
                raise ValueError("字幕条目索引不能重复。")
            selected.add(index)

    shifted = []
    for index, cue in enumerate(source):
        if index in selected:
            shifted.append(SubtitleCue(cue.start + offset, cue.end + offset, cue.text))
        else:
            shifted.append(cue)
    return shifted


def update_cue(
    cues: Iterable[SubtitleCue],
    index: int,
    *,
    start: float | None = None,
    end: float | None = None,
    text: str | None = None,
) -> list[SubtitleCue]:
    """返回只更新指定条目字段后的字幕列表，索引从 0 开始。"""

    updated = list(cues)
    if index < 0 or index >= len(updated):
        raise IndexError("字幕条目索引超出范围。")

    cue = updated[index]
    updated[index] = SubtitleCue(
        cue.start if start is None else start,
        cue.end if end is None else end,
        cue.text if text is None else text,
    )
    return updated


def clip_cues(
    cues: Iterable[SubtitleCue], start: float, end: float | None = None
) -> list[SubtitleCue]:
    """裁剪字幕并重置时间轴到 0，区间使用左闭右开边界。"""

    start = float(start)
    end = None if end is None else float(end)
    if not math.isfinite(start) or start < 0:
        raise ValueError("裁剪起点必须是非负有限数值。")
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ValueError("裁剪终点必须是大于起点的有限数值。")

    clipped = []
    for cue in cues:
        cue_start = max(cue.start, start)
        cue_end = min(cue.end, end) if end is not None else cue.end
        if cue_end > cue_start:
            clipped.append(SubtitleCue(cue_start - start, cue_end - start, cue.text))
    return clipped
