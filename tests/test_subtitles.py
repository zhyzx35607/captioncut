import pytest

from captioncut.subtitles import (
    SubtitleCue,
    clip_cues,
    parse_srt,
    read_srt,
    serialize_srt,
    shift_cues,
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
