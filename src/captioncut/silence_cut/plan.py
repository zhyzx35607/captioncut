"""静音剪辑计划的保留区间计算。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence


def select_keep_segments(
    duration: float, candidates: Sequence[Mapping[str, object]]
) -> list[tuple[float, float]]:
    """按候选静音段的 ``remove`` 标记返回需保留的源视频区间。"""
    try:
        length = float(duration)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("视频时长必须是有效数字。") from error
    if not math.isfinite(length) or length <= 0:
        raise ValueError("视频时长必须大于 0 秒。")

    keep: list[tuple[float, float]] = []
    cursor = 0.0
    previous_end = 0.0
    for index, candidate in enumerate(candidates, 1):
        if not isinstance(candidate, Mapping):
            raise ValueError(f"第 {index} 个静音区间格式无效。")
        try:
            start = float(candidate["start"])
            end = float(candidate["end"])
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"第 {index} 个静音区间缺少有效的起止时间。") from error
        remove = candidate.get("remove", True)
        if not isinstance(remove, bool):
            raise ValueError(f"第 {index} 个静音候选的 remove 必须是布尔值。")
        if (
            not math.isfinite(start)
            or not math.isfinite(end)
            or start < previous_end
            or end <= start
            or end > length
        ):
            raise ValueError("静音区间必须按时间升序排列、互不重叠并位于视频时长内。")
        previous_end = end

        if remove:
            if start > cursor:
                keep.append((cursor, start))
            cursor = end

    if cursor < length:
        keep.append((cursor, length))
    if not keep:
        raise ValueError("剪除后没有可保留的视频片段。")
    return keep
