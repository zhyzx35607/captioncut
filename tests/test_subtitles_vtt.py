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


def test_parse_vtt_keeps_sequence_identifiers_and_cue_order():
    source = (
        "WEBVTT\n\n"
        "2\n00:03.000 --> 00:04.000\nsecond\n\n"
        "first\n00:01.000 --> 00:02.000\nfirst\n"
    )

    assert parse_vtt(source) == [
        SubtitleCue(3, 4, "second"),
        SubtitleCue(1, 2, "first"),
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


def test_serialize_vtt_preserves_cue_and_multiline_text_order():
    cues = [
        SubtitleCue(3, 4, "later\nline two"),
        SubtitleCue(1, 2, "earlier"),
    ]

    serialized = serialize_vtt(cues)

    assert serialized.index("later\nline two") < serialized.index("earlier")


@pytest.mark.parametrize("identifier", ["NOTE", "NOTE comment", "STYLE", "REGION"])
def test_parse_vtt_preserves_cues_with_metadata_keyword_identifiers(identifier):
    source = f"WEBVTT\n\n{identifier}\n00:01.000 --> 00:02.000\n字幕\n"

    assert parse_vtt(source) == [SubtitleCue(1, 2, "字幕")]


@pytest.mark.parametrize(
    ("timing", "detail"),
    [
        ("00:60.000 --> 00:02.000", "时间码"),
        ("00:01.000 -> 00:02.000", "时间行无效"),
        ("00:02.000 --> 00:01.000", "晚于开始时间"),
    ],
)
def test_parse_vtt_reports_cue_identifier_and_timing_line(timing, detail):
    source = f"WEBVTT\n\nvalid\n00:00.000 --> 00:01.000\nok\n\nbroken\n{timing}\ntext\n"

    with pytest.raises(ValueError, match=r"字幕块 2.*broken.*第 8 行") as error:
        parse_vtt(source)

    assert detail in str(error.value)


def test_parse_vtt_reports_malformed_timestamp_candidate_at_its_line():
    source = "WEBVTT\n\n00:01,000\n字幕\n"

    with pytest.raises(ValueError, match=r"字幕块 1.*第 3 行：时间行无效"):
        parse_vtt(source)


def test_parse_vtt_localizes_header_and_missing_cue_text_errors():
    with pytest.raises(ValueError, match="第 1 行") as header_error:
        parse_vtt("缺少标头\n")

    assert "必须以 WEBVTT 标头开头" in str(header_error.value)

    with pytest.raises(ValueError, match=r"字幕块 1.*第 3 行：缺少字幕文本"):
        parse_vtt("WEBVTT\n\n00:01.000 --> 00:02.000\n")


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
