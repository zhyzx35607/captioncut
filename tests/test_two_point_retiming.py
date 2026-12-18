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


@pytest.mark.parametrize(
    "cue",
    [
        SubtitleCue(0, 1, "完全在零点前"),
        SubtitleCue(1, 2, "终点恰好为零"),
        SubtitleCue(1.5, 2.5, "跨过零点"),
    ],
    ids=["fully-before-zero", "ends-at-zero", "crosses-zero"],
)
def test_retiming_rejects_cues_mapped_before_zero(cue):
    source = [cue]

    with pytest.raises(ValueError, match="校正后的字幕时间"):
        apply_two_point_retiming(source, 2, 0, 12, 10)

    assert source == [cue]


@pytest.mark.parametrize(
    "cue",
    [
        SubtitleCue(0, 1, "完全在零点前"),
        SubtitleCue(1, 2, "终点恰好为零"),
        SubtitleCue(1.5, 2.5, "跨过零点"),
    ],
    ids=["fully-before-zero", "ends-at-zero", "crosses-zero"],
)
def test_retimed_srt_export_rejects_cues_mapped_before_zero(tmp_path, cue):
    source = [cue]
    output = tmp_path / "校正后.srt"

    with pytest.raises(ValueError, match="校正后的字幕时间"):
        write_retimed_srt(source, output, 2, 0, 12, 10)

    assert not output.exists()
    assert source == [cue]


def test_retiming_preserves_a_cue_starting_exactly_at_zero():
    source = [SubtitleCue(2, 3, "从零点开始")]

    assert apply_two_point_retiming(source, 2, 0, 12, 10) == [
        SubtitleCue(0, 1, "从零点开始")
    ]


def test_retimed_srt_export_preserves_a_cue_starting_exactly_at_zero(tmp_path):
    source = [SubtitleCue(2, 3, "从零点开始")]
    output = tmp_path / "校正后.srt"

    write_retimed_srt(source, output, 2, 0, 12, 10)

    assert read_srt(output) == [SubtitleCue(0, 1, "从零点开始")]
    assert source == [SubtitleCue(2, 3, "从零点开始")]
