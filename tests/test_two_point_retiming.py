import pytest

from captioncut.subtitles import SubtitleCue, read_srt, shift_cues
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


def test_two_anchor_mapping_hits_both_points_and_millisecond_midpoint():
    mapping = TwoPointMapping(1.125, 2.375, 5.125, 8.375)

    assert mapping.map_time(1.125) == 2.375
    assert mapping.map_time(5.125) == 8.375
    # The 3.125-second cue is exactly halfway between the anchors.
    assert mapping.map_time(3.125) == 5.375


def test_two_anchor_mapping_extrapolates_outside_the_anchor_interval_and_keeps_text_order():
    source = [
        SubtitleCue(0.125, 1.125, "锚点之前"),
        SubtitleCue(3.125, 3.625, "两点之间"),
        SubtitleCue(6.125, 7.125, "锚点之后"),
    ]
    original = list(source)

    result = apply_two_point_retiming(source, 1.125, 2.375, 5.125, 8.375)

    assert result == [
        SubtitleCue(0.875, 2.375, "锚点之前"),
        SubtitleCue(5.375, 6.125, "两点之间"),
        SubtitleCue(9.875, 11.375, "锚点之后"),
    ]
    assert [cue.text for cue in result] == [cue.text for cue in source]
    assert source == original


@pytest.mark.parametrize("offset", [0.5, -1.0])
def test_equal_anchor_offsets_match_legacy_shift_cues(offset):
    source = [
        SubtitleCue(0.25, 1.25, "第一条"),
        SubtitleCue(2, 3, "第二条"),
    ]

    retimed = apply_two_point_retiming(source, 1, 1 + offset, 4, 4 + offset)

    assert retimed == shift_cues(source, offset)


def test_two_anchor_retiming_counts_negative_starts_and_drops_fully_pre_zero_cues():
    source = [
        SubtitleCue(0, 0.5, "完全在零点前"),
        SubtitleCue(0.5, 1.5, "跨过零点"),
        SubtitleCue(2, 3, "零点之后"),
    ]

    result = apply_two_point_retiming(source, 1, 0, 3, 2)

    assert len(result) == 2
    assert sum(cue.start < 0 for cue in result) == 1
    assert result == [
        SubtitleCue(-0.5, 0.5, "跨过零点"),
        SubtitleCue(1, 2, "零点之后"),
    ]


@pytest.mark.parametrize(
    ("anchors", "message"),
    [
        ((-1, 0, 2, 3), "原时间不能小于 0"),
        ((1, 0, 1, 3), "字幕对齐点必须按时间递增"),
        ((1, 0, 2, -1), "目标时间不能小于 0"),
        ((1, 0, 2, 0), "视频对齐点必须按时间递增"),
    ],
)
def test_two_anchor_retiming_rejects_invalid_points_with_clear_chinese_message(
    anchors, message
):
    with pytest.raises(ValueError, match=message):
        TwoPointMapping(*anchors)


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
