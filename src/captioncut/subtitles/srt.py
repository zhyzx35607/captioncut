"""SRT 字幕读写与时间轴变换。"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class SubtitleCue:
    """一条字幕及其视频时间范围，单位为秒。"""

    start: float
    end: float
    text: str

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
    for block in re.split(r"\n[ \t]*\n+", normalized.strip()):
        lines = block.splitlines()
        if not lines:
            continue
        timing_index = 0 if "-->" in lines[0] else 1
        if timing_index >= len(lines):
            raise ValueError("SRT 条目缺少时间范围。")
        match = _TIMING.fullmatch(lines[timing_index])
        if match is None:
            raise ValueError(f"无效的 SRT 时间范围：{lines[timing_index]}")
        start = _time_to_seconds(match.group(1))
        # SRT 可在结束时间后附加位置或样式设置，只解析时间码。
        end_text = match.group(2).split(maxsplit=1)[0]
        end = _time_to_seconds(end_text)
        text = "\n".join(lines[timing_index + 1 :]).strip()
        if not text:
            raise ValueError("SRT 条目缺少字幕内容。")
        cues.append(SubtitleCue(start, end, text))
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

    offset = float(offset)
    if not math.isfinite(offset):
        raise ValueError("字幕偏移必须是有限数值。")
    shifted = []
    for cue in cues:
        start = cue.start + offset
        end = cue.end + offset
        if end <= 0:
            continue
        shifted.append(SubtitleCue(start, end, cue.text))
    return shifted


def shift_cue_range(
    cues: Iterable[SubtitleCue],
    start_index: int,
    end_index: int,
    offset: float,
) -> list[SubtitleCue]:
    """只平移字幕列表中按 0 起始索引指定的闭区间。"""

    source_cues = list(cues)
    if start_index > end_index:
        raise ValueError("选中字幕范围起点不能晚于终点。")
    if start_index < 0 or end_index >= len(source_cues):
        raise IndexError("选中字幕范围超出条目范围。")

    selected_cues = source_cues[start_index : end_index + 1]
    offset = float(offset)
    if not math.isfinite(offset):
        raise ValueError("字幕偏移必须是有限数值。")
    removed_cues = [cue for cue in selected_cues if cue.end + offset <= 0]
    if removed_cues:
        raise ValueError(
            f"偏移会使选中范围内 {len(removed_cues)} 条字幕完全早于或到达 0 秒，"
            "为避免丢失字幕已取消调整；请减小负偏移量或修改原字幕时间。"
        )

    shifted_range = shift_cues(selected_cues, offset)

    unchanged_cues = [SubtitleCue(cue.start, cue.end, cue.text) for cue in source_cues]
    return (
        unchanged_cues[:start_index]
        + shifted_range
        + unchanged_cues[end_index + 1 :]
    )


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
