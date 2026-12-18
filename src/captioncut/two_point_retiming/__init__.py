"""用两个时间点线性校正整条字幕轨。"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ..subtitles import SubtitleCue, write_srt


@dataclass(frozen=True, slots=True)
class TwoPointMapping:
    """将两个字幕原时间映射到视频对齐时间，并在整条时间轴上线性延伸。"""

    source_a: float
    target_a: float
    source_b: float
    target_b: float

    def __post_init__(self) -> None:
        try:
            values = tuple(
                float(value)
                for value in (self.source_a, self.target_a, self.source_b, self.target_b)
            )
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("双点对齐时间必须是有限数值。") from error
        if not all(math.isfinite(value) for value in values):
            raise ValueError("双点对齐时间必须是有限数值。")
        source_a, target_a, source_b, target_b = values
        if source_a < 0 or source_b <= source_a:
            raise ValueError("字幕对齐点必须按时间递增，且原时间不能小于 0。")
        if target_a < 0 or target_b <= target_a:
            raise ValueError("视频对齐点必须按时间递增，且目标时间不能小于 0。")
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
        target_time = self.target_a + (source_time - self.source_a) * self.scale
        if not math.isfinite(target_time) or target_time < 0:
            raise ValueError("校正后的字幕时间必须是有限且不小于 0 的数值。")
        return target_time


def apply_two_point_retiming(
    cues: Iterable[SubtitleCue],
    source_a: float,
    target_a: float,
    source_b: float,
    target_b: float,
) -> list[SubtitleCue]:
    """按两个对齐点调整字幕起止时间，返回新列表且不修改原字幕对象。

    当两个对齐点的偏移量相同时，线性倍率为 1，结果自然退化为整体平移。
    两个对齐点之间按线性关系插值，区间外按同一关系外推。任何映射到负时间的
    字幕都会被拒绝。
    """

    mapping = TwoPointMapping(source_a, target_a, source_b, target_b)
    adjusted: list[SubtitleCue] = []
    for cue in cues:
        start = mapping.map_time(cue.start)
        end = mapping.map_time(cue.end)
        adjusted.append(SubtitleCue(start, end, cue.text, source_line=cue.source_line))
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
