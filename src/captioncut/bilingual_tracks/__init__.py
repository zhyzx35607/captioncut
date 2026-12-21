"""双语字幕轨道的时间对齐、修正与 SRT 合并。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..subtitles import SubtitleCue, read_srt, serialize_srt

DisplayMode = Literal["primary", "secondary", "bilingual"]


@dataclass(frozen=True, slots=True)
class AlignmentConflict:
    """当前配对或同序号候选中时间不一致的具体字幕条目。"""

    primary_indices: tuple[int, ...]
    secondary_indices: tuple[int, ...]
    start: float
    end: float
    start_delta: float
    end_delta: float
    kind: Literal["matched", "same_index_candidate"] = "matched"

    @property
    def message(self) -> str:
        primary = "、".join(str(index + 1) for index in self.primary_indices)
        secondary = "、".join(str(index + 1) for index in self.secondary_indices)
        return (
            f"主字幕第 {primary} 条与第二语言第 {secondary} 条时间不一致"
            f"（第二语言起点差 {self.start_delta:+.3f} 秒，"
            f"终点差 {self.end_delta:+.3f} 秒）。"
        )


@dataclass(frozen=True, slots=True)
class BilingualRow:
    """编辑器中的一行对应关系；任一侧为空表示尚未匹配。"""

    primary_index: int | None
    secondary_index: int | None
    primary: SubtitleCue | None
    secondary: SubtitleCue | None

    @property
    def start(self) -> float:
        cues = [cue for cue in (self.primary, self.secondary) if cue is not None]
        return min(cue.start for cue in cues)

    @property
    def end(self) -> float:
        cues = [cue for cue in (self.primary, self.secondary) if cue is not None]
        return max(cue.end for cue in cues)

    @property
    def matched(self) -> bool:
        return self.primary is not None and self.secondary is not None


def _copy_cues(cues: Iterable[SubtitleCue]) -> list[SubtitleCue]:
    return [SubtitleCue(cue.start, cue.end, cue.text) for cue in cues]


def _same_timeline(primary: list[SubtitleCue], secondary: list[SubtitleCue]) -> bool:
    return len(primary) == len(secondary) and all(
        left.start == right.start and left.end == right.end
        for left, right in zip(primary, secondary)
    )


def _initial_pairs(
    primary: list[SubtitleCue], secondary: list[SubtitleCue]
) -> dict[int, int]:
    """按交叠时长由大到小建立确定的一对一初始匹配。"""

    if _same_timeline(primary, secondary):
        return {index: index for index in range(len(primary))}

    overlaps: list[tuple[float, float, int, int]] = []
    for primary_index, left in enumerate(primary):
        for secondary_index, right in enumerate(secondary):
            overlap = min(left.end, right.end) - max(left.start, right.start)
            if overlap > 0:
                # 重叠时长相同则优先选择中心点更接近的一对。
                center_distance = abs((left.start + left.end) - (right.start + right.end))
                overlaps.append((overlap, -center_distance, primary_index, secondary_index))

    pairs: dict[int, int] = {}
    used_secondary: set[int] = set()
    for _overlap, _distance, primary_index, secondary_index in sorted(
        overlaps, key=lambda item: (-item[0], -item[1], item[2], item[3])
    ):
        if primary_index not in pairs and secondary_index not in used_secondary:
            pairs[primary_index] = secondary_index
            used_secondary.add(secondary_index)
    return pairs


def _alignment_conflicts(
    primary: list[SubtitleCue],
    secondary: list[SubtitleCue],
    pairs: Mapping[int, int],
) -> list[AlignmentConflict]:
    """检查当前配对，以及同段数字幕逐条时间轴的差异。"""

    candidates = set(pairs.items())
    if len(primary) == len(secondary):
        candidates.update((index, index) for index in range(len(primary)))

    conflicts: list[AlignmentConflict] = []
    for primary_index, secondary_index in candidates:
        left = primary[primary_index]
        right = secondary[secondary_index]
        start_delta = right.start - left.start
        end_delta = right.end - left.end
        if start_delta or end_delta:
            conflicts.append(
                AlignmentConflict(
                    (primary_index,),
                    (secondary_index,),
                    min(left.start, right.start),
                    max(left.end, right.end),
                    start_delta,
                    end_delta,
                    (
                        "matched"
                        if pairs.get(primary_index) == secondary_index
                        else "same_index_candidate"
                    ),
                )
            )

    return sorted(
        conflicts,
        key=lambda conflict: (
            conflict.start,
            conflict.end,
            conflict.primary_indices,
            conflict.secondary_indices,
        ),
    )


class BilingualTrack:
    """两条本地字幕轨及其一对一时间对应关系。"""

    def __init__(
        self,
        primary: Iterable[SubtitleCue],
        secondary: Iterable[SubtitleCue],
        *,
        pairs: Mapping[int, int] | None = None,
        source_paths: tuple[str | Path, str | Path] | None = None,
    ) -> None:
        self.primary = _copy_cues(primary)
        self.secondary = _copy_cues(secondary)
        self.source_paths = (
            tuple(Path(path) for path in source_paths) if source_paths is not None else None
        )
        self._pairs = (
            _initial_pairs(self.primary, self.secondary) if pairs is None else dict(pairs)
        )
        self._validate_pairs()

    @classmethod
    def from_files(cls, primary_path: str | Path, secondary_path: str | Path) -> BilingualTrack:
        """读取两份 UTF-8 SRT，并根据时间交叠自动对齐。"""

        primary = Path(primary_path)
        secondary = Path(secondary_path)
        return cls(
            read_srt(primary),
            read_srt(secondary),
            source_paths=(primary, secondary),
        )

    @property
    def pairs(self) -> dict[int, int]:
        """返回主字幕索引到第二语言索引的副本，索引从 0 开始。"""

        return dict(self._pairs)

    @property
    def conflicts(self) -> list[AlignmentConflict]:
        """返回时间不同的当前配对和同段数字幕的同序号条目。"""

        return _alignment_conflicts(self.primary, self.secondary, self._pairs)

    @property
    def rows(self) -> list[BilingualRow]:
        """按时间顺序返回已匹配和未匹配的编辑器行。"""

        secondary_to_primary = {right: left for left, right in self._pairs.items()}
        rows = [
            BilingualRow(
                index,
                self._pairs.get(index),
                cue,
                self.secondary[self._pairs[index]] if index in self._pairs else None,
            )
            for index, cue in enumerate(self.primary)
        ]
        rows.extend(
            BilingualRow(None, index, None, cue)
            for index, cue in enumerate(self.secondary)
            if index not in secondary_to_primary
        )
        return sorted(rows, key=lambda row: (row.start, row.end, row.primary_index is None))

    def _validate_pairs(self) -> None:
        used_secondary: set[int] = set()
        for primary_index, secondary_index in self._pairs.items():
            if not 0 <= primary_index < len(self.primary):
                raise IndexError("主字幕条目索引超出范围。")
            if not 0 <= secondary_index < len(self.secondary):
                raise IndexError("第二语言字幕条目索引超出范围。")
            if secondary_index in used_secondary:
                raise ValueError("每条第二语言字幕只能匹配一条主字幕。")
            used_secondary.add(secondary_index)

    def pair(self, primary_index: int, secondary_index: int) -> list[BilingualRow]:
        """手动匹配两条字幕；被选中的旧匹配会先解除。"""

        if not 0 <= primary_index < len(self.primary):
            raise IndexError("主字幕条目索引超出范围。")
        if not 0 <= secondary_index < len(self.secondary):
            raise IndexError("第二语言字幕条目索引超出范围。")
        self._pairs = {
            left: right
            for left, right in self._pairs.items()
            if left != primary_index and right != secondary_index
        }
        self._pairs[primary_index] = secondary_index
        return self.rows

    def unpair(self, *, primary_index: int | None = None, secondary_index: int | None = None) -> list[BilingualRow]:
        """解除指定主字幕或第二语言字幕的匹配，必须且只能传入一个索引。"""

        if (primary_index is None) == (secondary_index is None):
            raise ValueError("请指定一侧字幕的索引来解除匹配。")
        if primary_index is not None:
            if not 0 <= primary_index < len(self.primary):
                raise IndexError("主字幕条目索引超出范围。")
            self._pairs.pop(primary_index, None)
        else:
            if secondary_index is None or not 0 <= secondary_index < len(self.secondary):
                raise IndexError("第二语言字幕条目索引超出范围。")
            self._pairs = {
                left: right for left, right in self._pairs.items() if right != secondary_index
            }
        return self.rows

    def visible_cues(self, mode: DisplayMode = "bilingual") -> list[SubtitleCue]:
        """返回预览字幕；双语按上下两行合并，保留未修正的时间范围。"""

        if mode == "primary":
            return _copy_cues(self.primary)
        if mode == "secondary":
            return _copy_cues(self.secondary)
        if mode != "bilingual":
            raise ValueError("显示模式须为 primary、secondary 或 bilingual。")

        cues: list[SubtitleCue] = []
        for row in self.rows:
            lines = [cue.text for cue in (row.primary, row.secondary) if cue is not None]
            cues.append(SubtitleCue(row.start, row.end, "\n".join(lines)))
        return cues

    def to_srt(self, mode: DisplayMode = "bilingual") -> str:
        """生成 SRT 文本；双语导出要求逐条匹配且时间一致。"""

        if mode == "bilingual":
            conflicts = self.conflicts
            if conflicts:
                raise ValueError(
                    "双语字幕存在时间对齐冲突，无法导出："
                    + " ".join(conflict.message for conflict in conflicts)
                )
            if any(not row.matched for row in self.rows):
                raise ValueError("双语字幕存在未匹配条目，请完成逐条匹配后再导出。")
        return serialize_srt(self.visible_cues(mode))

    def write_srt(self, path: str | Path, mode: DisplayMode = "bilingual") -> Path:
        """写出合并字幕，并拒绝覆盖两份导入的原字幕。"""

        target = Path(path)
        if self.source_paths is not None:
            resolved_target = target.resolve()
            if any(resolved_target == source.resolve() for source in self.source_paths):
                raise ValueError("合并字幕输出路径不能覆盖导入的原字幕文件。")
        content = self.to_srt(mode)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target


def align_cues(
    primary: Iterable[SubtitleCue], secondary: Iterable[SubtitleCue]
) -> list[BilingualRow]:
    """按时间交叠初次对齐两条字幕并返回时间排序的对应行。"""

    return BilingualTrack(primary, secondary).rows


def project_overlapping_cues(
    primary: Iterable[SubtitleCue], secondary: Iterable[SubtitleCue]
) -> tuple[list[SubtitleCue], int]:
    """将有正时长交叠的第二语言字幕投影到主字幕时间轴。"""

    primary_cues = list(primary)
    secondary_cues = list(secondary)
    projected: list[SubtitleCue] = []
    unmatched_count = 0

    for primary_cue in primary_cues:
        matches = [
            secondary_cue
            for secondary_cue in secondary_cues
            if secondary_cue.text.strip()
            and min(primary_cue.end, secondary_cue.end)
            - max(primary_cue.start, secondary_cue.start)
            > 0
        ]
        if not matches:
            unmatched_count += 1

        text = "\n".join(
            [primary_cue.text, *(secondary_cue.text for secondary_cue in matches)]
        )
        projected.append(
            SubtitleCue(
                primary_cue.start,
                primary_cue.end,
                text,
                source_line=primary_cue.source_line,
            )
        )

    return projected, unmatched_count


__all__ = [
    "AlignmentConflict",
    "BilingualRow",
    "BilingualTrack",
    "DisplayMode",
    "align_cues",
    "project_overlapping_cues",
]
