import pytest

from captioncut.subtitles import SubtitleCue, parse_vtt, read_vtt, serialize_vtt, write_vtt


def test_parse_vtt_header_metadata_identifiers_settings_and_multiline_text():
    source = (
        "\ufeffWEBVTT - sample\r\n"
        "Kind: captions\r\n"
        "Language: zh\r\n"
        "\r\n"
        "NOTE exported comment\r\n"
        "ignored note text\r\n"
        "\r\n"
        "STYLE\r\n"
        "::cue { color: white; }\r\n"
        "\r\n"
        "REGION\r\n"
        "id:region1\r\n"
        "\r\n"
        "intro\r\n"
        "00:01.250 --> 00:02.500 align:start\r\n"
        "你好 <b>朋友</b>\r\n"
        "第二行\r\n"
        "\r\n"
        "00:00:03.000 --> 00:00:04.125\r\n"
        "之后\r\n"
    )

    assert parse_vtt(source) == [
        SubtitleCue(1.25, 2.5, "你好 <b>朋友</b>\n第二行"),
        SubtitleCue(3, 4.125, "之后"),
    ]


def test_serialize_vtt_round_trip_uses_header_and_millisecond_timestamps():
    cues = [
        SubtitleCue(1.25, 2.5, "第一行\n第二行"),
        SubtitleCue(3, 4.125, "字幕"),
    ]

    serialized = serialize_vtt(cues)

    assert serialized == (
        "WEBVTT\n\n"
        "00:00:01.250 --> 00:00:02.500\n第一行\n第二行\n\n"
        "00:00:03.000 --> 00:00:04.125\n字幕\n"
    )
    assert parse_vtt(serialized) == cues


@pytest.mark.parametrize("identifier", ["NOTE", "NOTE comment", "STYLE", "REGION"])
def test_parse_vtt_preserves_cues_with_metadata_keyword_identifiers(identifier):
    source = f"WEBVTT\n\n{identifier}\n00:01.000 --> 00:02.000\n字幕\n"

    assert parse_vtt(source) == [SubtitleCue(1, 2, "字幕")]


def test_vtt_file_read_write_uses_utf8_and_creates_parent_directories(tmp_path):
    source = tmp_path / "source.vtt"
    target = tmp_path / "nested" / "captions.vtt"
    source.write_text(
        "\ufeffWEBVTT\n\n00:01.000 --> 00:02.000\n你好\n",
        encoding="utf-8",
    )

    write_vtt(read_vtt(source), target)

    assert target.read_bytes().startswith(b"WEBVTT\n")
    assert read_vtt(target) == [SubtitleCue(1, 2, "你好")]


@pytest.mark.parametrize(
    "source",
    [
        "00:00:01.000 --> 00:00:02.000\n缺少标头",
        "WEBVTT\n\n00:60.000 --> 01:00.000\n分钟无效",
        "WEBVTT\n\n00:01.000 --> 00:02.000",
        "WEBVTT\n\n00:02.000 --> 00:01.000\n结束早于开始",
    ],
)
def test_parse_vtt_rejects_invalid_header_timing_or_text(source):
    with pytest.raises(ValueError):
        parse_vtt(source)
