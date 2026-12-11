"""静音剪辑的可调保留边缘逻辑。"""

import math
from collections.abc import Mapping, Sequence

from ..silence_trimmer import SilenceSegment


def trim_silence_segments(
    segments: Sequence[object],
    *,
    keep_before: float = 0.15,
    keep_after: float = 0.15,
) -> list[SilenceSegment]:
    """返回可删除区间，并在每段静音的首尾各保留指定秒数。

    ``keep_before`` 保留静音区间开始处的内容，``keep_after`` 保留结束处的
    内容。两项都为 0 时，返回与检测结果相同的区间。
    """

    before = _keep_duration(keep_before, "静音前保留时长")
    after = _keep_duration(keep_after, "静音后保留时长")
    trimmed: list[SilenceSegment] = []
    previous_end = 0.0

    for index, value in enumerate(segments, 1):
        try:
            if isinstance(value, Mapping):
                start = float(value["start"])
                end = float(value["end"])
            else:
                start = float(value.start)
                end = float(value.end)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"第 {index} 个静音区间缺少有效的起止时间。") from error

        if (
            not math.isfinite(start)
            or not math.isfinite(end)
            or start < previous_end
            or end <= start
        ):
            raise ValueError("静音区间必须按时间升序排列，互不重叠且结束时间晚于开始时间。")
        previous_end = end

        cut_start = start + before
        cut_end = end - after
        if cut_end > cut_start:
            trimmed.append(SilenceSegment(cut_start, cut_end))

    return trimmed


def _keep_duration(value: float, label: str) -> float:
    try:
        duration = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{label}必须是有效数字。") from error
    if not math.isfinite(duration) or duration < 0:
        raise ValueError(f"{label}必须是大于或等于 0 的有限数值。")
    return duration


__all__ = ["SilenceSegment", "trim_silence_segments"]
