import sys

import pytest

from captioncut.subtitles import SubtitleCue, read_srt
from captioncut.two_point_retiming import (
    TwoPointMapping,
    apply_two_point_retiming,
    write_retimed_srt,
)


def test_two_points_adjust_the_full_track_without_mutating_source(tmp_path):
    source = [
        SubtitleCue(2, 3, "开头"),
        SubtitleCue(7, 8, "中间"),
        SubtitleCue(12, 13, "结尾"),
    ]

    result = apply_two_point_retiming(source, 2, 3, 12, 15)

    assert result == [
        SubtitleCue(3, 4.2, "开头"),
        SubtitleCue(9, 10.2, "中间"),
        SubtitleCue(15, 16.2, "结尾"),
    ]
    assert source == [
        SubtitleCue(2, 3, "开头"),
        SubtitleCue(7, 8, "中间"),
        SubtitleCue(12, 13, "结尾"),
    ]

    output = tmp_path / "校正后.srt"
    write_retimed_srt(source, output, 2, 3, 12, 15)
    assert read_srt(output) == result


def test_equal_offsets_produce_an_overall_shift():
    mapping = TwoPointMapping(2, 4, 12, 14)
    assert mapping.map_time(7) == 9
    assert apply_two_point_retiming([SubtitleCue(7, 8, "字幕")], 2, 4, 12, 14) == [
        SubtitleCue(9, 10, "字幕")
    ]


def test_anchor_times_map_exactly_to_their_targets():
    mapping = TwoPointMapping(0, 0, 0.1, 1.7)

    assert mapping.map_time(mapping.source_a) == mapping.target_a
    assert mapping.map_time(mapping.source_b) == mapping.target_b


@pytest.mark.parametrize(
    ("source_b", "target_b"),
    [
        (5e-324, 1e308),  # The slope overflows to infinity.
        (1e308, 5e-324),  # The positive slope underflows to zero.
    ],
)
def test_mapping_rejects_unrepresentable_slope(source_b, target_b):
    with pytest.raises(ValueError, match="倍率"):
        TwoPointMapping(0, 0, source_b, target_b)


def test_mapping_rejects_non_finite_result_for_finite_source_time():
    mapping = TwoPointMapping(0, 0, 2, 3)

    with pytest.raises(ValueError, match="有限数值范围"):
        mapping.map_time(sys.float_info.max)


def test_retiming_preserves_crossing_zero_and_drops_cues_ending_at_zero():
    source = [
        SubtitleCue(0, 1, "完全在零点前"),
        SubtitleCue(1, 2, "终点恰好为零"),
        SubtitleCue(1.5, 2.5, "跨过零点"),
        SubtitleCue(2, 3, "起点恰好为零"),
    ]

    result = apply_two_point_retiming(source, 2, 0, 12, 10)

    assert result == [
        SubtitleCue(-0.5, 0.5, "跨过零点"),
        SubtitleCue(0, 1, "起点恰好为零"),
    ]


def test_retimed_srt_export_trims_crossing_zero_and_drops_pre_zero_cues(tmp_path):
    source = [
        SubtitleCue(0, 0.5, "完全在零点前"),
        SubtitleCue(1.5, 2.5, "跨过零点"),
        SubtitleCue(2, 3, "从零点开始"),
    ]
    output = tmp_path / "校正后.srt"

    write_retimed_srt(source, output, 2, 0, 12, 10)

    assert output.read_text(encoding="utf-8") == (
        "1\n00:00:00,000 --> 00:00:00,500\n跨过零点\n\n"
        "2\n00:00:00,000 --> 00:00:01,000\n从零点开始\n"
    )
