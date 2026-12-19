from __future__ import annotations

import heapq
import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Protocol


class _Cue(Protocol):
    start: float
    end: float
    text: str


@dataclass(frozen=True, slots=True)
class QualityIssue:
    kind: Literal["gap", "overlap", "out_of_order", "reading_speed"]
    cue_index: int
    related_cue_index: int | None
    start: float
    end: float
    value: float
    threshold: float
    message: str


@dataclass(frozen=True, slots=True)
class TimelineIssue:
    kind: Literal["out_of_order", "overlap", "beyond_duration"]
    cue_index: int
    related_cue_index: int | None
    start: float
    end: float
    message: str


def _threshold(value: float, name: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a finite non-negative number") from None
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return parsed


def check_subtitle_quality(
    cues: Iterable[_Cue],
    *,
    gap_threshold: float = 3.0,
    max_chars_per_second: float = 20.0,
) -> list[QualityIssue]:
    gap_limit = _threshold(gap_threshold, "gap_threshold")
    speed_limit = _threshold(max_chars_per_second, "max_chars_per_second")
    indexed_cues = []
    for index, cue in enumerate(cues, start=1):
        try:
            start = float(cue.start)
            end = float(cue.end)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"cue {index} must have finite start and end times") from None
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            raise ValueError(f"cue {index} must have finite times and positive duration")
        if not isinstance(cue.text, str):
            raise ValueError(f"cue {index} text must be a string")
        indexed_cues.append((index, cue, start, end))
    ordered_cues = sorted(
        indexed_cues,
        key=lambda item: (item[2], item[3], item[0]),
    )
    issues: list[QualityIssue] = []
    for previous, current in zip(indexed_cues, indexed_cues[1:]):
        previous_index, _, previous_start, _ = previous
        cue_index, _, cue_start, cue_end = current
        if cue_start < previous_start:
            issues.append(
                QualityIssue(
                    kind="out_of_order",
                    cue_index=cue_index,
                    related_cue_index=previous_index,
                    start=cue_start,
                    end=cue_end,
                    value=previous_start - cue_start,
                    threshold=0.0,
                    message=(
                        f"第 {cue_index} 条字幕开始时间早于第 {previous_index} 条，"
                        "输入顺序倒退。"
                    ),
                )
            )

    active_cues: dict[int, tuple[float, float]] = {}
    active_ends: list[tuple[float, int]] = []
    furthest_end: float | None = None
    furthest_index: int | None = None

    for cue_index, cue, cue_start, cue_end in ordered_cues:
        while active_ends and active_ends[0][0] <= cue_start:
            _, expired_index = heapq.heappop(active_ends)
            active_cues.pop(expired_index, None)

        duration = cue_end - cue_start
        chars_per_second = len(cue.text) / duration
        if chars_per_second > speed_limit:
            issues.append(
                QualityIssue(
                    kind="reading_speed",
                    cue_index=cue_index,
                    related_cue_index=None,
                    start=cue_start,
                    end=cue_end,
                    value=chars_per_second,
                    threshold=speed_limit,
                    message=(
                        f"第 {cue_index} 条字幕阅读速度为 "
                        f"{chars_per_second:.2f} 字/秒，超过阈值 {speed_limit:.2f} 字/秒。"
                    ),
                )
            )

        if furthest_end is not None and cue_start > furthest_end:
            gap = cue_start - furthest_end
            if gap > gap_limit:
                issues.append(
                    QualityIssue(
                        kind="gap",
                        cue_index=cue_index,
                        related_cue_index=furthest_index,
                        start=furthest_end,
                        end=cue_start,
                        value=gap,
                        threshold=gap_limit,
                        message=(
                            f"第 {furthest_index} 条与第 {cue_index} 条字幕之间空档 "
                            f"{gap:.2f} 秒，超过阈值 {gap_limit:.2f} 秒。"
                        ),
                    )
                )

        for related_index, (related_start, related_end) in active_cues.items():
            overlap_start = max(related_start, cue_start)
            overlap_end = min(related_end, cue_end)
            overlap = overlap_end - overlap_start
            issues.append(
                QualityIssue(
                    kind="overlap",
                    cue_index=cue_index,
                    related_cue_index=related_index,
                    start=overlap_start,
                    end=overlap_end,
                    value=overlap,
                    threshold=0.0,
                    message=(
                        f"第 {related_index} 条与第 {cue_index} 条字幕重叠 "
                        f"{overlap:.2f} 秒。"
                    ),
                )
            )

        active_cues[cue_index] = (cue_start, cue_end)
        heapq.heappush(active_ends, (cue_end, cue_index))

        if furthest_end is None or cue_end >= furthest_end:
            furthest_end = cue_end
            furthest_index = cue_index

    return issues


def check_subtitle_timeline(
    cues: Iterable[_Cue], media_duration: float | None = None
) -> tuple[TimelineIssue, ...]:
    duration_limit: float | None = None
    if media_duration is not None:
        duration_limit = _threshold(media_duration, "media_duration")

    indexed_cues: list[tuple[int, float, float]] = []
    try:
        cue_iterator = iter(cues)
    except TypeError:
        raise ValueError("cues must be an iterable of cues") from None

    for cue_index, cue in enumerate(cue_iterator, start=1):
        try:
            cue_start = float(cue.start)
            cue_end = float(cue.end)
        except (AttributeError, TypeError, ValueError, OverflowError):
            raise ValueError(
                f"cue {cue_index} must have finite start and end times"
            ) from None
        if not math.isfinite(cue_start) or not math.isfinite(cue_end):
            raise ValueError(f"cue {cue_index} must have finite start and end times")
        if cue_end <= cue_start:
            raise ValueError(
                f"cue {cue_index} must have finite times and positive duration"
            )
        indexed_cues.append((cue_index, cue_start, cue_end))

    issues: list[TimelineIssue] = []
    for previous, current in zip(indexed_cues, indexed_cues[1:]):
        previous_index, previous_start, _ = previous
        current_index, current_start, current_end = current
        if current_start < previous_start:
            issues.append(
                TimelineIssue(
                    kind="out_of_order",
                    cue_index=current_index,
                    related_cue_index=previous_index,
                    start=current_start,
                    end=current_end,
                    message=(
                        f"第 {current_index} 条字幕开始时间早于第 {previous_index} 条，"
                        "输入顺序倒退。"
                    ),
                )
            )

    active_cues: dict[int, tuple[float, float]] = {}
    active_ends: list[tuple[float, int]] = []
    overlap_pairs: list[tuple[int, int]] = []
    chronological_cues = sorted(indexed_cues, key=lambda cue: (cue[1], cue[0]))
    for cue_index, cue_start, cue_end in chronological_cues:
        while active_ends and active_ends[0][0] <= cue_start:
            _, expired_index = heapq.heappop(active_ends)
            active_cues.pop(expired_index, None)

        for active_index in active_cues:
            overlap_pairs.append(
                (min(active_index, cue_index), max(active_index, cue_index))
            )

        active_cues[cue_index] = (cue_start, cue_end)
        heapq.heappush(active_ends, (cue_end, cue_index))

    for left_index, right_index in sorted(overlap_pairs):
        _, left_start, left_end = indexed_cues[left_index - 1]
        _, right_start, right_end = indexed_cues[right_index - 1]
        overlap_start = max(left_start, right_start)
        overlap_end = min(left_end, right_end)
        issues.append(
            TimelineIssue(
                kind="overlap",
                cue_index=right_index,
                related_cue_index=left_index,
                start=overlap_start,
                end=overlap_end,
                message=(
                    f"第 {left_index} 条与第 {right_index} 条字幕重叠 "
                    f"{overlap_end - overlap_start:.2f} 秒。"
                ),
            )
        )

    if duration_limit is not None:
        for cue_index, cue_start, cue_end in indexed_cues:
            if cue_end > duration_limit:
                issues.append(
                    TimelineIssue(
                        kind="beyond_duration",
                        cue_index=cue_index,
                        related_cue_index=None,
                        start=max(cue_start, duration_limit),
                        end=cue_end,
                        message=(
                            f"第 {cue_index} 条字幕超出媒体时长 "
                            f"{duration_limit:.2f} 秒。"
                        ),
                    )
                )

    return tuple(issues)
