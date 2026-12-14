from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from captioncut import subtitle_translation
from captioncut.subtitle_translation import TranslationProject, translate_cues
from captioncut.subtitles import SubtitleCue, parse_srt


def _response(text: str) -> io.BytesIO:
    return io.BytesIO(
        json.dumps(
            {"responseStatus": 200, "responseData": {"translatedText": text}}
        ).encode("utf-8")
    )


def test_translation_encodes_each_cue_and_keeps_source_timeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cues = [SubtitleCue(0.125, 2.5, "你好 & welcome?\n第二行"), SubtitleCue(2, 3, "再见")]
    original = [(cue.start, cue.end, cue.text) for cue in cues]
    responses = [_response(" Hello &amp; welcome! "), _response("Goodbye")]
    request = Mock(side_effect=responses)
    monkeypatch.setattr(subtitle_translation, "urlopen", request)

    project = translate_cues(cues, "zh-CN", "en")

    assert project.translations == ["Hello & welcome!", "Goodbye"]
    assert request.call_count == 2
    for call, source in zip(request.call_args_list, cues):
        url = urlsplit(call.args[0])
        assert url.scheme == "https"
        assert url.netloc == "api.mymemory.translated.net"
        assert parse_qs(url.query) == {"q": [source.text], "langpair": ["zh-CN|en"]}
        assert call.kwargs == {"timeout": 15}
    assert all(response.closed for response in responses)
    assert [(cue.start, cue.end, cue.text) for cue in cues] == original
    assert project.to_track().pairs == {0: 0, 1: 1}
    assert project.to_track().visible_cues("secondary") == [
        SubtitleCue(0.125, 2.5, "Hello & welcome!"),
        SubtitleCue(2, 3, "Goodbye"),
    ]


@pytest.mark.parametrize("text", ["a" * 501, "中" * 167])
def test_oversized_later_cue_is_rejected_before_any_request(
    text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = Mock()
    monkeypatch.setattr(subtitle_translation, "urlopen", request)

    with pytest.raises(ValueError, match="第 2 条字幕超过 500 字节"):
        translate_cues([SubtitleCue(0, 1, "valid"), SubtitleCue(1, 2, text)], "en", "fr")

    request.assert_not_called()


def test_exact_utf8_byte_limit_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    text = "中" * 166 + "ab"
    monkeypatch.setattr(subtitle_translation, "urlopen", Mock(return_value=_response("ok")))

    assert translate_cues([SubtitleCue(0, 1, text)], "zh-CN", "en").translations == ["ok"]


@pytest.mark.parametrize(
    ("source_language", "target_language"),
    [("xx", "en"), ("en", "xx"), ("en", "en")],
)
def test_invalid_languages_do_not_send_subtitles(
    source_language: str, target_language: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = Mock()
    monkeypatch.setattr(subtitle_translation, "urlopen", request)

    with pytest.raises(ValueError):
        translate_cues([SubtitleCue(0, 1, "private")], source_language, target_language)

    request.assert_not_called()


def test_empty_cues_are_rejected_without_request(monkeypatch: pytest.MonkeyPatch) -> None:
    request = Mock()
    monkeypatch.setattr(subtitle_translation, "urlopen", request)

    with pytest.raises(ValueError):
        translate_cues([], "en", "fr")

    request.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        URLError("SECRET in request URL"),
        TimeoutError("SECRET timed out"),
        HTTPError("https://example.invalid/?q=SECRET", 503, "SECRET", {}, None),
        b"not JSON: SECRET",
        b"\xff",
        [],
        {"responseStatus": 429, "responseDetails": "SECRET"},
        {"responseStatus": 200, "quotaFinished": True},
        {"responseStatus": 200, "responseData": None},
        {"responseStatus": 200, "responseData": {"translatedText": None}},
        {"responseStatus": 200, "responseData": {"translatedText": "  "}},
    ],
)
def test_service_failures_are_safe_errors_without_source_text(
    failure: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    if isinstance(failure, Exception):
        request = Mock(side_effect=failure)
    else:
        content = failure if isinstance(failure, bytes) else json.dumps(failure).encode()
        request = Mock(return_value=io.BytesIO(content))
    monkeypatch.setattr(subtitle_translation, "urlopen", request)
    cue = SubtitleCue(0, 1, "SECRET")

    with pytest.raises(ValueError) as caught:
        translate_cues([cue], "en", "fr")

    assert "SECRET" not in str(caught.value)
    assert cue == SubtitleCue(0, 1, "SECRET")
    request.assert_called_once()


def test_translation_failure_reports_cue_and_stops_remaining_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = Mock(side_effect=[_response("first"), URLError("offline"), _response("third")])
    monkeypatch.setattr(subtitle_translation, "urlopen", request)
    cues = [SubtitleCue(index, index + 1, "source") for index in range(3)]

    with pytest.raises(ValueError, match="第 2 条字幕"):
        translate_cues(cues, "en", "fr")

    assert request.call_count == 2
    assert [cue.text for cue in cues] == ["source"] * 3


def test_project_copies_inputs_and_exports_independent_track() -> None:
    cues = [SubtitleCue(0.125, 1.5, "source")]
    translations = [" traduction "]
    project = TranslationProject("en", "fr", cues, translations)
    cues[0].text = "changed outside"
    translations[0] = "changed outside"
    track = project.to_track()
    track.primary[0].text = "changed track"
    track.secondary[0].text = "changed track"

    assert project.source_cues == [SubtitleCue(0.125, 1.5, "source")]
    assert project.translations == ["traduction"]
    project.edit(0, " nouvelle traduction ")
    assert project.translations == ["nouvelle traduction"]


@pytest.mark.parametrize("index", [-1, 1, True, "0"])
def test_project_edit_rejects_invalid_index(index: object) -> None:
    project = TranslationProject("en", "fr", [SubtitleCue(0, 1, "source")], ["translation"])

    with pytest.raises(IndexError):
        project.edit(index, "updated")

    assert project.translations == ["translation"]


def test_project_json_round_trip_and_exports_preserve_source(tmp_path: Path) -> None:
    source = tmp_path / "source.srt"
    original = "1\n00:00:00,125 --> 00:00:01,500\n你好\n"
    source.write_text(original, encoding="utf-8")
    project = TranslationProject(
        "zh-CN", "en", parse_srt(original), ["Hello"], source
    )
    saved = project.save(tmp_path / "nested" / "review.json")

    restored = TranslationProject.load(saved)
    restored.edit(0, "Good morning")
    secondary = restored.export(tmp_path / "secondary.srt")
    bilingual = restored.export(tmp_path / "bilingual.srt", "bilingual")

    assert restored.source_path == source
    assert restored.source_cues == project.source_cues
    assert parse_srt(secondary.read_text(encoding="utf-8")) == [
        SubtitleCue(0.125, 1.5, "Good morning")
    ]
    assert parse_srt(bilingual.read_text(encoding="utf-8")) == [
        SubtitleCue(0.125, 1.5, "你好\nGood morning")
    ]
    assert source.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("operation", ["save", "export"])
@pytest.mark.parametrize("alias", ["same", "symlink", "hardlink"])
def test_project_rejects_source_overwrite_through_aliases(
    operation: str, alias: str, tmp_path: Path
) -> None:
    source = tmp_path / "source.srt"
    source.write_text("original source", encoding="utf-8")
    target = source
    if alias != "same":
        target = tmp_path / "alias.srt"
        if alias == "symlink":
            target.symlink_to(source)
        else:
            target.hardlink_to(source)
    project = TranslationProject("en", "fr", [SubtitleCue(0, 1, "source")], ["texte"], source)

    with pytest.raises(ValueError, match="不能覆盖原始字幕"):
        getattr(project, operation)(target)

    assert source.read_text(encoding="utf-8") == "original source"
