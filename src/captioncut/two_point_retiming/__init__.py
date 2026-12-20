"""用两个时间点线性校正整条字幕轨。"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ..subtitles import SubtitleCue, write_srt
from ..subtitles.srt import _seconds_to_milliseconds


@dataclass(frozen=True, slots=True)
class TwoPointMapping:
    """将两个字幕原时间映射到视频对齐时间，并在整条时间轴上线性延伸。"""

    source_a: float
    target_a: float
    source_b: float
    target_b: float

    def __post_init__(self) -> None:
        values = tuple(float(value) for value in (self.source_a, self.target_a, self.source_b, self.target_b))
        if not all(math.isfinite(value) for value in values):
            raise ValueError("双点对齐时间必须是有限数值。")
        source_a, target_a, source_b, target_b = values
        if source_a < 0 or source_b < 0:
            raise ValueError("原字幕锚点时间不能小于 0。")
        if source_a == source_b:
            raise ValueError("原字幕的两个对齐点不能相同。")
        if source_b < source_a:
            raise ValueError("第二个原字幕对齐点必须晚于第一个对齐点。")
        if target_a < 0 or target_b < 0:
            raise ValueError("视频锚点时间不能小于 0。")
        if target_a == target_b:
            raise ValueError("视频的两个目标时间不能相同。")
        if target_b < target_a:
            raise ValueError("视频目标时间顺序与原字幕相反，不能进行反向映射。")
        object.__setattr__(self, "source_a", source_a)
        object.__setattr__(self, "target_a", target_a)
        object.__setattr__(self, "source_b", source_b)
        object.__setattr__(self, "target_b", target_b)

    @property
    def scale(self) -> float:
        return (self.target_b - self.target_a) / (self.source_b - self.source_a)

    def map_time(self, source_time: float) -> float:
        """映射任意字幕时刻，两个对齐点之外也使用相同线性关系外推。"""

        source_time = float(source_time)
        if not math.isfinite(source_time):
            raise ValueError("字幕时间必须是有限数值。")
        return self.target_a + (source_time - self.source_a) * self.scale


def apply_two_point_retiming(
    cues: Iterable[SubtitleCue],
    source_a: float,
    target_a: float,
    source_b: float,
    target_b: float,
) -> list[SubtitleCue]:
    """按两个对齐点调整字幕起止时间，返回新列表且不修改原字幕对象。

    当两个对齐点的偏移量相同时，线性倍率为 1，结果自然退化为整体平移。
    每条字幕必须保留为非负、有限且毫秒精度下仍有正时长的区间，
    否则报告字幕序号并拒绝整次校正，不裁剪、延长或丢弃字幕。
    """

    mapping = TwoPointMapping(source_a, target_a, source_b, target_b)
    adjusted: list[SubtitleCue] = []
    for index, cue in enumerate(cues, start=1):
        try:
            start = mapping.map_time(cue.start)
            end = mapping.map_time(cue.end)
        except (ValueError, OverflowError) as error:
            raise ValueError(f"第 {index} 条字幕校正失败：{error}") from error
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError(f"第 {index} 条字幕校正后时间必须是有限数值。")
        if start < 0:
            raise ValueError(f"第 {index} 条字幕校正后开始时间不能小于 0。")
        if end <= start:
            raise ValueError(f"第 {index} 条字幕校正后结束时间必须大于开始时间。")
        try:
            start_milliseconds = _seconds_to_milliseconds(start)
            end_milliseconds = _seconds_to_milliseconds(end)
        except (ValueError, OverflowError) as error:
            raise ValueError(f"第 {index} 条字幕校正后时间超出 SRT 毫秒时间范围。") from error
        if end_milliseconds <= start_milliseconds:
            raise ValueError(f"第 {index} 条字幕校正后按毫秒精度取整时，结束时间必须大于开始时间。")
        adjusted.append(SubtitleCue(start, end, cue.text))
    return adjusted


def write_retimed_srt(
    cues: Iterable[SubtitleCue],
    path: str | Path,
    source_a: float,
    target_a: float,
    source_b: float,
    target_b: float,
) -> Path:
    """将双点校正后的字幕写入指定 SRT 路径，复用现有字幕导出逻辑。"""

    adjusted = apply_two_point_retiming(cues, source_a, target_a, source_b, target_b)
    return write_srt(adjusted, path)


__all__ = ["TwoPointMapping", "apply_two_point_retiming", "write_retimed_srt"]
