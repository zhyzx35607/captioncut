from __future__ import annotations

from pathlib import Path

import pytest

from captioncut.subtitles import SubtitleCue, convert_subtitle_files, read_srt, read_vtt


def test_batch_conversion_defaults_to_the_other_format_and_preserves_cues(
    tmp_path: Path,
) -> None:
    srt_source = tmp_path / "captions.srt"
    vtt_source = tmp_path / "notes.vtt"
    srt_text = "1\n00:00:01,125 --> 00:00:02,500\n第一行\n第二行\n"
    vtt_text = "WEBVTT\n\ncue-id\n00:03.250 --> 00:04.500 align:start\nHello\nworld\n"
    srt_source.write_text(srt_text, encoding="utf-8")
    vtt_source.write_text(vtt_text, encoding="utf-8")

    outputs = convert_subtitle_files(
        [srt_source, vtt_source], tmp_path / "converted"
    )

    assert outputs == [
        tmp_path / "converted" / "captions.vtt",
        tmp_path / "converted" / "notes.srt",
    ]
    assert read_vtt(outputs[0]) == [SubtitleCue(1.125, 2.5, "第一行\n第二行")]
    assert read_srt(outputs[1]) == [SubtitleCue(3.25, 4.5, "Hello\nworld")]
    assert srt_source.read_text(encoding="utf-8") == srt_text
    assert vtt_source.read_text(encoding="utf-8") == vtt_text


def test_batch_conversion_validates_all_inputs_before_writing(tmp_path: Path) -> None:
    valid_source = tmp_path / "valid.srt"
    invalid_source = tmp_path / "broken.srt"
    output_directory = tmp_path / "converted"
    valid_source.write_text("1\n00:00:00,000 --> 00:00:01,000\n有效\n", encoding="utf-8")
    invalid_source.write_text("not an SRT file\n", encoding="utf-8")

    with pytest.raises(ValueError, match="broken.srt") as error:
        convert_subtitle_files(
            [valid_source, invalid_source], output_directory, target_format=".vtt"
        )

    assert "无效的输入字幕文件" in str(error.value)
    assert not output_directory.exists()


def test_batch_conversion_rejects_unsupported_input_and_target_formats(
    tmp_path: Path,
) -> None:
    invalid_source = tmp_path / "captions.txt"
    invalid_source.write_text("字幕", encoding="utf-8")

    with pytest.raises(ValueError, match="captions.txt") as input_error:
        convert_subtitle_files([invalid_source], tmp_path / "converted")

    assert "无效的输入字幕文件" in str(input_error.value)

    valid_source = tmp_path / "captions.srt"
    valid_source.write_text("1\n00:00:00,000 --> 00:00:01,000\n字幕\n", encoding="utf-8")
    with pytest.raises(ValueError, match="输出字幕格式"):
        convert_subtitle_files([valid_source], tmp_path / "converted", target_format="ass")


def test_batch_conversion_rejects_colliding_output_names_before_writing(
    tmp_path: Path,
) -> None:
    first_source = tmp_path / "first" / "captions.srt"
    second_source = tmp_path / "second" / "captions.srt"
    first_source.parent.mkdir()
    second_source.parent.mkdir()
    for source in (first_source, second_source):
        source.write_text("1\n00:00:00,000 --> 00:00:01,000\n字幕\n", encoding="utf-8")
    output_directory = tmp_path / "converted"

    with pytest.raises(ValueError, match="captions.srt.*相同的输出路径"):
        convert_subtitle_files([first_source, second_source], output_directory)

    assert not output_directory.exists()
