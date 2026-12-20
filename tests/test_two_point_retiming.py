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

    if offset < 0:
        with pytest.raises(ValueError, match="第 1 条字幕.*开始时间不能小于 0"):
            apply_two_point_retiming(source, 1, 1 + offset, 4, 4 + offset)
        source = source[1:]

    assert apply_two_point_retiming(source, 1, 1 + offset, 4, 4 + offset) == shift_cues(
        source, offset
    )


def test_two_anchor_retiming_counts_negative_starts_and_drops_fully_pre_zero_cues():
    source = [
        SubtitleCue(0, 0.5, "完全在零点前"),
        SubtitleCue(0.5, 1.5, "跨过零点"),
        SubtitleCue(2, 3, "零点之后"),
    ]

    original = list(source)

    with pytest.raises(ValueError, match="第 1 条字幕.*开始时间不能小于 0"):
        apply_two_point_retiming(source, 1, 0, 3, 2)
    with pytest.raises(ValueError, match="第 1 条字幕.*开始时间不能小于 0"):
        apply_two_point_retiming(source[1:], 1, 0, 3, 2)

    assert source == original


@pytest.mark.parametrize(
    ("anchors", "message"),
    [
        ((-1, 0, 2, 3), "原字幕锚点时间不能小于 0"),
        ((1, 0, -1, 3), "原字幕锚点时间不能小于 0"),
        ((1, 0, 1, 3), "原字幕的两个对齐点不能相同"),
        ((1, -1, 2, 3), "视频锚点时间不能小于 0"),
        ((1, 0, 2, -1), "视频锚点时间不能小于 0"),
        ((1, 0, 2, 0), "视频的两个目标时间不能相同"),
    ],
)
def test_two_anchor_retiming_rejects_invalid_points_with_clear_chinese_message(
    anchors, message
):
    with pytest.raises(ValueError, match=message):
        TwoPointMapping(*anchors)


@pytest.mark.parametrize(
    ("anchors", "message"),
    [
        ((2, 0, 1, 3), "第二个原字幕对齐点必须晚于第一个对齐点"),
        ((1, 3, 2, 2), "视频目标时间顺序与原字幕相反，不能进行反向映射"),
    ],
)
def test_two_anchor_retiming_rejects_reversed_points_with_clear_chinese_message(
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

    for start_index in range(3):
        with pytest.raises(ValueError, match="第 1 条字幕.*开始时间不能小于 0"):
            apply_two_point_retiming(source[start_index:], 2, 0, 12, 10)

    assert apply_two_point_retiming(source[3:], 2, 0, 12, 10) == [
        SubtitleCue(0, 1, "起点恰好为零")
    ]


def test_retimed_srt_export_trims_crossing_zero_and_drops_pre_zero_cues(tmp_path):
    source = [
        SubtitleCue(0, 0.5, "完全在零点前"),
        SubtitleCue(1.5, 2.5, "跨过零点"),
        SubtitleCue(2, 3, "从零点开始"),
    ]
    output = tmp_path / "校正后.srt"

    with pytest.raises(ValueError, match="第 1 条字幕.*开始时间不能小于 0"):
        write_retimed_srt(source, output, 2, 0, 12, 10)

    assert not output.exists()


def test_retiming_reports_the_index_of_a_later_negative_cue_without_overwriting(tmp_path):
    source = [SubtitleCue(3, 4, "有效字幕"), SubtitleCue(1.5, 2.5, "跨过零点")]
    original = list(source)
    output = tmp_path / "原有字幕.srt"
    output.write_text("保留原有文件", encoding="utf-8")

    with pytest.raises(ValueError, match="第 2 条字幕.*开始时间不能小于 0"):
        write_retimed_srt(source, output, 2, 0, 12, 10)

    assert output.read_text(encoding="utf-8") == "保留原有文件"
    assert source == original


@pytest.mark.parametrize("cue_start, cue_end", [(1e308, 1.1e308), (1, 1e308)])
def test_retiming_rejects_nonfinite_mapped_intervals_with_cue_index(cue_start, cue_end):
    source = [SubtitleCue(0, 1, "有效字幕"), SubtitleCue(cue_start, cue_end, "时间溢出")]

    with pytest.raises(ValueError, match="第 2 条字幕.*有限数值"):
        apply_two_point_retiming(source, 0, 0, 1, 2)


@pytest.mark.parametrize("invalid_time", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("field", ["start", "end"])
def test_retiming_reports_nonfinite_source_times_with_cue_index(invalid_time, field):
    cue = SubtitleCue(1, 2, "损坏的时间")
    setattr(cue, field, invalid_time)

    with pytest.raises(ValueError, match="第 1 条字幕.*有限数值"):
        apply_two_point_retiming([cue], 0, 0, 1, 1)


def test_retiming_rejects_intervals_collapsed_by_floating_point_mapping():
    source = [SubtitleCue(0, 0.1, "浮点精度不足")]

    with pytest.raises(ValueError, match="第 1 条字幕.*结束时间必须大于开始时间"):
        apply_two_point_retiming(source, 0, 1e16, 1, 1e16 + 2)


@pytest.mark.parametrize("cue_start, cue_end", [(2, 2.001), (3.9984, 4.0016)])
def test_retiming_rejects_millisecond_collapsed_intervals_before_export(
    tmp_path, cue_start, cue_end
):
    source = [SubtitleCue(0, 1, "有效字幕"), SubtitleCue(cue_start, cue_end, "毫秒内坍缩")]
    output = tmp_path / "不应输出.srt"

    with pytest.raises(ValueError, match="第 2 条字幕.*毫秒精度.*结束时间必须大于开始时间"):
        apply_two_point_retiming(source, 0, 0, 4, 1)
    with pytest.raises(ValueError, match="第 2 条字幕.*毫秒精度.*结束时间必须大于开始时间"):
        write_retimed_srt(source, output, 0, 0, 4, 1)

    assert not output.exists()


def test_retiming_reports_srt_millisecond_overflow_with_cue_index():
    source = [SubtitleCue(1e306, 2e306, "毫秒转换溢出")]

    with pytest.raises(ValueError, match="第 1 条字幕.*SRT 毫秒时间范围"):
        apply_two_point_retiming(source, 0, 0, 1, 1)


def test_retiming_preserves_every_valid_cue_and_uses_existing_srt_rounding(tmp_path):
    source = [SubtitleCue(0.0004, 0.0006, "跨毫秒边界"), SubtitleCue(1, 2, "正常字幕")]
    output = tmp_path / "有效校正.srt"

    result = apply_two_point_retiming(iter(source), 0, 0, 1, 1)
    write_retimed_srt(source, output, 0, 0, 1, 1)

    assert result == source
    assert all(adjusted is not original for adjusted, original in zip(result, source))
    assert read_srt(output) == [
        SubtitleCue(0, 0.001, "跨毫秒边界"),
        SubtitleCue(1, 2, "正常字幕"),
    ]
