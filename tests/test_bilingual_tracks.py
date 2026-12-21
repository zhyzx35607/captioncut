from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.bilingual_tracks import (
    AlignmentConflict,
    BilingualTrack,
    project_overlapping_cues,
)
from captioncut.subtitles import SubtitleCue, parse_srt
from captioncut.video.render import render_video

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sample.mp4"


def _frame(path: Path, second: float) -> bytes:
    return subprocess.check_output(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(second),
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
    )


def test_project_overlapping_cues_uses_primary_timeline_and_secondary_source_order() -> None:
    primary = [SubtitleCue(1, 4, "主字幕", source_line=80)]
    secondary = [
        SubtitleCue(3, 4.1, "后段。", source_line=1),
        SubtitleCue(1.2, 2, "前段\n保留换行！", source_line=30),
        SubtitleCue(1.2, 2.5, "同起点后段", source_line=2),
    ]

    projected, unmatched_count = project_overlapping_cues(primary, secondary)

    assert unmatched_count == 0
    assert len(projected) == 1
    assert (projected[0].start, projected[0].end) == (1, 4)
    assert projected[0].text == "主字幕\n后段。\n前段\n保留换行！\n同起点后段"
    assert projected[0].source_line == 80
    assert primary[0].text == "主字幕"


def test_project_overlapping_cues_reuses_secondary_for_multiple_primary_cues() -> None:
    primary = [SubtitleCue(0, 2, "第一条"), SubtitleCue(2, 4, "第二条")]
    secondary = [SubtitleCue(1.5, 2.5, "跨界译文")]

    projected, unmatched_count = project_overlapping_cues(primary, secondary)

    assert unmatched_count == 0
    assert projected == [
        SubtitleCue(0, 2, "第一条\n跨界译文"),
        SubtitleCue(2, 4, "第二条\n跨界译文"),
    ]


def test_project_overlapping_cues_keeps_unmatched_primary_and_ignores_isolated_secondary() -> None:
    primary = [SubtitleCue(0, 1, "主字幕一"), SubtitleCue(3, 4, "主字幕二")]
    secondary = [
        SubtitleCue(1, 2, "仅接触边界"),
        SubtitleCue(4, 5, "孤立辅助字幕"),
    ]

    blank = SubtitleCue(0.2, 0.8, "placeholder")
    blank.text = "  \t  "
    secondary.append(blank)
    projected, unmatched_count = project_overlapping_cues(primary, secondary)

    assert projected == primary
    assert unmatched_count == 2


def test_equal_count_and_identical_timeline_align_by_segment_index() -> None:
    primary = [
        SubtitleCue(0, 2, "主字幕 1"),
        SubtitleCue(1, 3, "主字幕 2"),
    ]
    secondary = [
        SubtitleCue(0, 2, "译文 1"),
        SubtitleCue(1, 3, "译文 2"),
    ]

    track = BilingualTrack(primary, secondary)

    assert track.pairs == {0: 0, 1: 1}
    assert track.conflicts == []
    assert track.visible_cues("bilingual") == [
        SubtitleCue(0, 2, "主字幕 1\n译文 1"),
        SubtitleCue(1, 3, "主字幕 2\n译文 2"),
    ]
    assert parse_srt(track.to_srt()) == track.visible_cues("bilingual")


def test_overlap_alignment_reports_exact_paired_entries_and_deltas() -> None:
    track = BilingualTrack(
        [SubtitleCue(0, 2, "主字幕 1"), SubtitleCue(2, 4, "主字幕 2")],
        [SubtitleCue(1, 3, "译文")],
    )

    assert track.pairs == {0: 0}
    assert track.conflicts == [AlignmentConflict((0,), (0,), 0, 3, 1, 1, "matched")]
    assert track.conflicts[0].message == (
        "主字幕第 1 条与第二语言第 1 条时间不一致"
        "（第二语言起点差 +1.000 秒，终点差 +1.000 秒）。"
    )


@pytest.mark.parametrize(
    ("secondary_start", "secondary_end", "start_delta", "end_delta"),
    [
        (1.001, 2, 0.001, 0),
        (1, 2.001, 0, 0.001),
        (0.999, 1.999, -0.001, -0.001),
        (3, 4, 2, 2),
    ],
)
def test_timeline_differences_are_reported_even_without_overlap(
    secondary_start: float,
    secondary_end: float,
    start_delta: float,
    end_delta: float,
) -> None:
    track = BilingualTrack(
        [SubtitleCue(1, 2, "主字幕")],
        [SubtitleCue(secondary_start, secondary_end, "译文")],
    )

    assert len(track.conflicts) == 1
    conflict = track.conflicts[0]
    assert conflict.primary_indices == (0,)
    assert conflict.secondary_indices == (0,)
    assert conflict.start_delta == pytest.approx(start_delta)
    assert conflict.end_delta == pytest.approx(end_delta)
    with pytest.raises(ValueError, match="时间对齐冲突") as error:
        track.to_srt()
    assert conflict.message in str(error.value)


def test_same_index_differences_are_reported_when_overlap_matches_other_entries() -> None:
    track = BilingualTrack(
        [SubtitleCue(0, 1, "主字幕 1"), SubtitleCue(2, 3, "主字幕 2")],
        [SubtitleCue(2, 3, "译文 1"), SubtitleCue(4, 5, "译文 2")],
    )

    assert track.pairs == {1: 0}
    assert track.conflicts == [
        AlignmentConflict((0,), (0,), 0, 3, 2, 2, "same_index_candidate"),
        AlignmentConflict((1,), (1,), 2, 5, 2, 2, "same_index_candidate"),
    ]


@pytest.mark.parametrize("missing", ["primary", "secondary"])
def test_unmatched_entries_block_bilingual_but_not_monolingual_export(
    missing: str,
) -> None:
    primary = [SubtitleCue(0, 1, "主字幕")]
    secondary = [SubtitleCue(0, 1, "译文")]
    if missing == "primary":
        primary = []
    else:
        secondary = []
    track = BilingualTrack(primary, secondary)

    assert track.conflicts == []
    assert len(track.visible_cues("bilingual")) == 1
    with pytest.raises(ValueError, match="未匹配条目"):
        track.to_srt()
    assert parse_srt(track.to_srt("primary")) == primary
    assert parse_srt(track.to_srt("secondary")) == secondary


@pytest.mark.parametrize("secondary", [[SubtitleCue(0.001, 1, "译文")], []])
def test_rejected_bilingual_export_has_no_filesystem_side_effects(
    tmp_path: Path, secondary: list[SubtitleCue]
) -> None:
    track = BilingualTrack([SubtitleCue(0, 1, "主字幕")], secondary)
    existing = tmp_path / "existing.srt"
    existing.write_bytes(b"keep this output")

    with pytest.raises(ValueError):
        track.write_srt(existing)
    assert existing.read_bytes() == b"keep this output"

    nested = tmp_path / "not-created" / "output.srt"
    with pytest.raises(ValueError):
        track.write_srt(nested)
    assert not nested.parent.exists()


def test_align_correct_switch_and_write_combined_srt_without_changing_sources(
    tmp_path: Path,
) -> None:
    primary = tmp_path / "原文.srt"
    secondary = tmp_path / "译文.srt"
    primary.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n你好\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\n欢迎回来\n",
        encoding="utf-8",
    )
    secondary.write_text(
        "1\n00:00:00,700 --> 00:00:01,400\nHello\n\n"
        "2\n00:00:03,200 --> 00:00:04,000\nWelcome back\n",
        encoding="utf-8",
    )
    original_primary = primary.read_bytes()
    original_secondary = secondary.read_bytes()

    track = BilingualTrack.from_files(primary, secondary)
    assert track.pairs == {0: 0}
    assert [row.matched for row in track.rows] == [True, False, False]
    conflicts = track.conflicts
    assert [conflict.primary_indices for conflict in conflicts] == [(0,), (1,)]
    assert [conflict.secondary_indices for conflict in conflicts] == [(0,), (1,)]
    assert [conflict.start_delta for conflict in conflicts] == pytest.approx([0.2, 1.2])
    assert [conflict.end_delta for conflict in conflicts] == pytest.approx([-0.1, 1])

    track.pair(1, 1)
    assert track.pairs == {0: 0, 1: 1}
    assert [conflict.kind for conflict in conflicts] == [
        "matched",
        "same_index_candidate",
    ]
    assert [conflict.kind for conflict in track.conflicts] == ["matched", "matched"]
    assert [conflict.start_delta for conflict in track.conflicts] == pytest.approx(
        [conflict.start_delta for conflict in conflicts]
    )
    assert [conflict.end_delta for conflict in track.conflicts] == pytest.approx(
        [conflict.end_delta for conflict in conflicts]
    )
    assert track.visible_cues("primary") == [
        SubtitleCue(0.5, 1.5, "你好"),
        SubtitleCue(2, 3, "欢迎回来"),
    ]
    assert track.visible_cues("secondary") == [
        SubtitleCue(0.7, 1.4, "Hello"),
        SubtitleCue(3.2, 4, "Welcome back"),
    ]
    assert track.visible_cues("bilingual") == [
        SubtitleCue(0.5, 1.5, "你好\nHello"),
        SubtitleCue(2, 4, "欢迎回来\nWelcome back"),
    ]

    merged = tmp_path / "双语.srt"
    with pytest.raises(ValueError, match="时间对齐冲突"):
        track.write_srt(merged)
    assert not merged.exists()
    assert parse_srt(track.to_srt("primary")) == track.primary
    assert parse_srt(track.to_srt("secondary")) == track.secondary

    track.secondary = [
        SubtitleCue(0.5, 1.5, "Hello"),
        SubtitleCue(2, 3, "Welcome back"),
    ]
    assert track.conflicts == []
    track.write_srt(merged)
    assert parse_srt(merged.read_text(encoding="utf-8")) == track.visible_cues("bilingual")
    for source in (primary, secondary):
        with pytest.raises(ValueError, match="不能覆盖"):
            track.write_srt(source)
    assert primary.read_bytes() == original_primary
    assert secondary.read_bytes() == original_secondary


def test_ffmpeg_exports_bilingual_video_and_burns_both_lines(tmp_path: Path) -> None:
    primary = tmp_path / "原文.srt"
    secondary = tmp_path / "译文.srt"
    primary.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\n你好世界\n", encoding="utf-8"
    )
    secondary.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\nHello world\n", encoding="utf-8"
    )
    originals = (primary.read_bytes(), secondary.read_bytes())
    output = tmp_path / "双语成片.mp4"
    merged = tmp_path / "双语.srt"
    baseline = tmp_path / "无字幕.mp4"

    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), env.get("PYTHONPATH", "")))
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "render",
            str(FIXTURE),
            "--subtitles",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--subtitle-mode",
            "bilingual",
            "--output",
            str(output),
            "--srt-output",
            str(merged),
            "--font-size",
            "22",
            "--position",
            "20",
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=env,
    )
    render_video(FIXTURE, [], baseline, font_size=22, position=20)

    assert parse_srt(merged.read_text(encoding="utf-8")) == [
        SubtitleCue(0.5, 2.0, "你好世界\nHello world")
    ]
    assert (primary.read_bytes(), secondary.read_bytes()) == originals
    metadata = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(output),
            ],
            text=True,
        )
    )
    assert float(metadata["format"]["duration"]) == pytest.approx(3.0, abs=0.15)

    plain = _frame(baseline, 0.9)
    rendered = _frame(output, 0.9)
    width, height = 320, 180
    assert len(plain) == len(rendered) == width * height * 3
    # The two ASS text lines occupy separate vertical bands; both must change
    # relative to an otherwise identical FFmpeg render with no subtitle cues.
    for top, bottom in ((90, 123), (124, 150)):
        changed = sum(
            abs(plain[offset] - rendered[offset]) > 20
            for y in range(top, bottom)
            for offset in range(y * width * 3, (y + 1) * width * 3)
        )
        assert changed > 100

