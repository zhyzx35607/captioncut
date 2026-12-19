import pytest

from captioncut.subtitles import (
    SubtitleCue,
    clip_cues,
    parse_srt,
    read_srt,
    serialize_srt,
    shift_cues,
    shift_cues_with_stats,
    shift_selected_cues,
    write_srt,
)


def test_srt_round_trip_preserves_bom_multiline_and_milliseconds():
    source = "\ufeff1\r\n00:00:01,125 --> 00:00:02,500\r\n第一行\r\n第二行\r\n"

    cues = parse_srt(source)
    restored = parse_srt(serialize_srt(cues))

    assert restored == [SubtitleCue(1.125, 2.5, "第一行\n第二行")]


def test_srt_file_read_write_uses_utf8(tmp_path):
    source = tmp_path / "input.srt"
    target = tmp_path / "output" / "captions.srt"
    source.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8-sig")

    write_srt(read_srt(source), target)

    assert target.read_bytes().startswith(b"1\n")
    assert read_srt(target) == [SubtitleCue(0, 1, "你好")]


def test_shift_and_clip_cues_crop_overlap_and_exclude_boundary_only_cues():
    cues = [
        SubtitleCue(1, 2, "裁剪起点前结束"),
        SubtitleCue(2, 5, "跨越裁剪区间"),
        SubtitleCue(6, 7, "从结束点开始"),
    ]

    shifted = shift_cues(cues, -1)
    clipped = clip_cues(shifted, 1, 4)

    assert clipped == [SubtitleCue(0, 3, "跨越裁剪区间")]


def test_shift_cues_preserves_negative_start_for_cues_crossing_zero():
    source = [
        SubtitleCue(1, 2, "跨过零点"),
        SubtitleCue(2, 3, "从零点开始"),
        SubtitleCue(0, 0.5, "完全在零点前"),
    ]

    shifted = shift_cues(source, -1.5)

    assert shifted == [
        SubtitleCue(-0.5, 0.5, "跨过零点"),
        SubtitleCue(0.5, 1.5, "从零点开始"),
    ]


def test_shift_cues_with_stats_counts_crossing_and_removed_cues_without_inverting():
    source = [
        SubtitleCue(0.125, 1.25, "跨零\n保留第二行"),
        SubtitleCue(0.125, 0.25, "完全移除"),
        SubtitleCue(1.5, 2, "后续字幕"),
    ]

    result = shift_cues_with_stats(source, -0.25)

    assert result.clipped_count == 1
    assert result.removed_count == 1
    assert result.cues == [
        SubtitleCue(-0.125, 1, "跨零\n保留第二行"),
        SubtitleCue(1.25, 1.75, "后续字幕"),
    ]
    restored = parse_srt(serialize_srt(result.cues))
    assert restored == [
        SubtitleCue(0, 1, "跨零\n保留第二行"),
        SubtitleCue(1.25, 1.75, "后续字幕"),
    ]
    assert all(cue.end > cue.start for cue in restored)


def test_shift_cues_with_stats_counts_all_removed_cues():
    result = shift_cues_with_stats(
        [SubtitleCue(0.125, 0.25, "第一条"), SubtitleCue(0.5, 0.75, "第二条")],
        -1,
    )

    assert result.cues == []
    assert result.clipped_count == 0
    assert result.removed_count == 2


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        (
            0.125,
            [SubtitleCue(5.25, 6.375, "后置\n第二行"), SubtitleCue(1.5, 2.625, "前置")],
        ),
        (
            -0.125,
            [SubtitleCue(5, 6.125, "后置\n第二行"), SubtitleCue(1.25, 2.375, "前置")],
        ),
    ],
)
def test_shift_srt_preserves_millisecond_precision_body_and_input_order(offset, expected):
    source = parse_srt(
        "1\n00:00:05,125 --> 00:00:06,250\n后置\n第二行\n\n"
        "2\n00:00:01,375 --> 00:00:02,500\n前置\n"
    )

    shifted = shift_cues_with_stats(source, offset)

    assert shifted.cues == expected
    assert parse_srt(serialize_srt(shifted.cues)) == expected


def test_shift_selected_cues_shifts_only_selected_and_preserves_source_order():
    source = [
        SubtitleCue(1, 2, "第一个"),
        SubtitleCue(3, 4, "第二个"),
        SubtitleCue(5, 6, "第三个"),
    ]

    shifted = shift_selected_cues(source, 2.5, indexes=[2, 0])

    assert shifted == [
        SubtitleCue(3.5, 4.5, "第一个"),
        source[1],
        SubtitleCue(7.5, 8.5, "第三个"),
    ]
    assert shifted[1] is source[1]


def test_shift_selected_cues_defaults_to_all_and_keeps_pre_zero_cues():
    source = [SubtitleCue(0.25, 1, "字幕")]

    shifted = shift_selected_cues(source, -2)

    assert shifted == [SubtitleCue(-1.75, -1, "字幕")]


@pytest.mark.parametrize(
    ("indexes", "error"),
    [([-1], IndexError), ([1], IndexError), ([0, 0], ValueError), ([0.5], TypeError)],
)
def test_shift_selected_cues_rejects_invalid_indexes(indexes, error):
    with pytest.raises(error):
        shift_selected_cues([SubtitleCue(1, 2, "字幕")], 1, indexes=indexes)


def test_shift_selected_cues_rejects_non_finite_offset():
    with pytest.raises(ValueError, match="有限"):
        shift_selected_cues([], float("inf"))


def test_serialize_srt_trims_crossing_zero_and_drops_pre_zero_cues():
    cues = [
        SubtitleCue(-1, -0.1, "不写出"),
        SubtitleCue(-0.5, 0.25, "从零点写出"),
        SubtitleCue(0.25, 1, "保留原时间"),
    ]

    assert serialize_srt(cues) == (
        "1\n00:00:00,000 --> 00:00:00,250\n从零点写出\n\n"
        "2\n00:00:00,250 --> 00:00:01,000\n保留原时间\n"
    )


def test_clip_without_end_and_invalid_window():
    assert clip_cues([SubtitleCue(2, 4, "字幕")], 3) == [SubtitleCue(0, 1, "字幕")]

    with pytest.raises(ValueError, match="终点"):
        clip_cues([], 2, 2)
