from __future__ import annotations

import json
from pathlib import Path

import pytest

from captioncut.cli import main
from captioncut.subtitles import SubtitleCue, parse_srt
from captioncut.subtitle_translation import TranslationProject
from captioncut.subtitle_translation import cli as translation_cli


SOURCE_TEXT = (
    "1\n00:00:01,250 --> 00:00:02,500\n早上好\n\n"
    "2\n00:00:03,000 --> 00:00:04,125\n欢迎回来\n"
)


def _fake_translate(
    cues: list[SubtitleCue], source_language: str, target_language: str
) -> TranslationProject:
    return TranslationProject(
        source_language,
        target_language,
        cues,
        ["Good morning", "Welcome back"],
    )


def test_translate_cli_saves_review_and_bilingual_srt_without_touching_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "captions.srt"
    review = tmp_path / "review.json"
    output = tmp_path / "bilingual.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    monkeypatch.setattr(translation_cli, "translate_cues", _fake_translate)

    result = main(
        [
            "translate",
            str(source),
            "--source-language",
            "zh-CN",
            "--target-language",
            "en",
            "--review-output",
            str(review),
            "--output",
            str(output),
            "--mode",
            "bilingual",
        ]
    )

    assert result == 0
    assert source.read_text(encoding="utf-8") == SOURCE_TEXT
    project = TranslationProject.load(review)
    assert project.source_path == source.resolve()
    assert project.translations == ["Good morning", "Welcome back"]
    cues = parse_srt(output.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end, cue.text) for cue in cues] == [
        (1.25, 2.5, "早上好\nGood morning"),
        (3.0, 4.125, "欢迎回来\nWelcome back"),
    ]
    printed = capsys.readouterr().out
    assert "发送至 MyMemory" in printed
    assert "1. 1.250–2.500 秒" in printed
    assert "原文：早上好 | 译文：Good morning" in printed


@pytest.mark.parametrize(
    "content",
    [
        b"1\nSECRET_SOURCE\nsubtitle\n",
        b"1\nSECRET_SOURCE --> 00:00:02,000\nsubtitle\n",
        b"1\n00:00:01,000 --> 00:00:02,000\nSECRET_SOURCE\xff\n",
    ],
)
def test_translate_rejects_malformed_source_without_exposing_text_or_calling_service(
    content: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "captions.srt"
    review = tmp_path / "review.json"
    output = tmp_path / "translated.srt"
    source.write_bytes(content)

    def unexpected_translate(*_args, **_kwargs):
        raise AssertionError("service must not be called for malformed source")

    monkeypatch.setattr(translation_cli, "translate_cues", unexpected_translate)
    result = main(
        [
            "translate",
            str(source),
            "--source-language",
            "zh-CN",
            "--target-language",
            "en",
            "--review-output",
            str(review),
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert source.read_bytes() == content
    assert not review.exists()
    assert not output.exists()
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "源字幕格式无效" in printed.err
    assert "SECRET_SOURCE" not in printed.err


@pytest.mark.parametrize("invalid_part", ["start", "end", "json", "encoding"])
def test_translation_review_rejects_malformed_input_without_exposing_text_or_writing(
    invalid_part: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    review = tmp_path / "review.json"
    output = tmp_path / "translated.srt"
    data = _fake_translate(parse_srt(SOURCE_TEXT), "zh-CN", "en").to_dict()
    if invalid_part == "json":
        content = b'{"SECRET_REVIEW":'
    elif invalid_part == "encoding":
        content = b'{"SECRET_REVIEW": "\xff"}'
    else:
        data["source_cues"][0][invalid_part] = "SECRET_REVIEW"
        content = json.dumps(data, ensure_ascii=False).encode("utf-8")
    review.write_bytes(content)
    output.write_text("keep this", encoding="utf-8")

    result = main(
        [
            "translation-review",
            str(review),
            "--set",
            "1",
            "Edited text",
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert review.read_bytes() == content
    assert output.read_text(encoding="utf-8") == "keep this"
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "校对文件格式无效" in printed.err
    assert "SECRET_REVIEW" not in printed.err


def test_translation_review_previews_and_exports_without_editing_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    review = tmp_path / "review.json"
    output = tmp_path / "secondary.srt"
    project = _fake_translate(parse_srt(SOURCE_TEXT), "zh-CN", "en")
    project.save(review)
    saved_before = review.read_bytes()

    assert main(
        ["translation-review", str(review), "--output", str(output), "--mode", "secondary"]
    ) == 0

    assert review.read_bytes() == saved_before
    assert [cue.text for cue in parse_srt(output.read_text(encoding="utf-8"))] == [
        "Good morning",
        "Welcome back",
    ]
    assert "原文：早上好 | 译文：Good morning" in capsys.readouterr().out


def test_translation_review_validates_all_edits_before_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    review = tmp_path / "review.json"
    output = tmp_path / "translated.srt"
    _fake_translate(parse_srt(SOURCE_TEXT), "zh-CN", "en").save(review)
    saved_before = review.read_bytes()

    result = main(
        [
            "translation-review",
            str(review),
            "--set",
            "1",
            "Good day",
            "--set",
            "3",
            "Out of range",
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert review.read_bytes() == saved_before
    assert not output.exists()
    assert "超出范围" in capsys.readouterr().err


def test_translation_review_applies_repeated_edits_then_persists_and_exports(
    tmp_path: Path,
) -> None:
    review = tmp_path / "review.json"
    output = tmp_path / "translated.srt"
    _fake_translate(parse_srt(SOURCE_TEXT), "zh-CN", "en").save(review)

    assert main(
        [
            "translation-review",
            str(review),
            "--set",
            "1",
            "Good day",
            "--set",
            "2",
            "Welcome home",
            "--output",
            str(output),
        ]
    ) == 0

    assert TranslationProject.load(review).translations == ["Good day", "Welcome home"]
    assert [cue.text for cue in parse_srt(output.read_text(encoding="utf-8"))] == [
        "Good day",
        "Welcome home",
    ]


@pytest.mark.parametrize("command", ["review", "export"])
def test_translation_outputs_never_overwrite_input_or_source(
    command: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    review = tmp_path / "review.json"
    project = _fake_translate(parse_srt(SOURCE_TEXT), "zh-CN", "en")
    project.source_path = source.resolve()
    project.save(review)
    protected = review if command == "review" else source
    before = protected.read_bytes()

    arguments = ["translation-review", str(review), "--output", str(protected)]
    if command == "review":
        arguments.extend(["--set", "1", "Edited"])
    result = main(arguments)

    assert result == 1
    assert protected.read_bytes() == before
    assert "不能覆盖" in capsys.readouterr().err


def test_translate_rejects_output_parent_file_before_calling_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    parent_file = tmp_path / "not-a-directory"
    parent_file.write_text("protected", encoding="utf-8")
    called = False

    def unexpected_translate(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("service must not be called for invalid output paths")

    monkeypatch.setattr(translation_cli, "translate_cues", unexpected_translate)
    result = main(
        [
            "translate",
            str(source),
            "--source-language",
            "zh-CN",
            "--target-language",
            "en",
            "--review-output",
            str(parent_file / "review.json"),
        ]
    )

    assert result == 1
    assert not called
    assert parent_file.read_text(encoding="utf-8") == "protected"
    assert "不是目录" in capsys.readouterr().err


def test_translate_rejects_unsupported_language_during_argument_parsing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(
            [
                "translate",
                str(source),
                "--source-language",
                "xx",
                "--target-language",
                "en",
                "--review-output",
                str(tmp_path / "review.json"),
            ]
        )
    assert error.value.code == 2
    assert "不支持的语言代码" in capsys.readouterr().err


@pytest.mark.parametrize("index", ["-1", "0", "3", "invalid"])
def test_translation_review_rejects_invalid_indexes_without_writing(
    index: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    review = tmp_path / "review.json"
    _fake_translate(parse_srt(SOURCE_TEXT), "zh-CN", "en").save(review)
    before = review.read_bytes()

    result = main(["translation-review", str(review), "--set", index, "Edit"])

    assert result == 1
    assert review.read_bytes() == before
    assert capsys.readouterr().err


@pytest.mark.parametrize(
    "conflict", ["review-source", "srt-source", "same-output", "review-parent", "srt-parent"]
)
def test_translate_rejects_conflicting_paths_before_network_or_writes(
    conflict: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    review = tmp_path / "review.json"
    output = tmp_path / "output.srt"
    if conflict == "review-source":
        review = source
    elif conflict == "srt-source":
        output = source
    elif conflict == "same-output":
        output = review
    elif conflict == "review-parent":
        output = review / "output.srt"
    elif conflict == "srt-parent":
        review = output / "review.json"

    def unexpected_translate(*_args, **_kwargs):
        raise AssertionError("service must not be called for invalid output paths")

    monkeypatch.setattr(translation_cli, "translate_cues", unexpected_translate)
    result = main(
        [
            "translate",
            str(source),
            "--source-language",
            "zh-CN",
            "--target-language",
            "en",
            "--review-output",
            str(review),
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert source.read_text(encoding="utf-8") == SOURCE_TEXT
    assert set(tmp_path.iterdir()) == {source}
    assert "不能" in capsys.readouterr().err


@pytest.mark.parametrize("alias_type", ["hardlink", "symlink"])
@pytest.mark.parametrize("command", ["translate", "translation-review"])
def test_translation_commands_protect_source_file_aliases(
    alias_type: str,
    command: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    alias = tmp_path / "alias.srt"
    if alias_type == "hardlink":
        alias.hardlink_to(source)
    else:
        alias.symlink_to(source)
    review = tmp_path / "review.json"
    if command == "translate":
        arguments = [
            command,
            str(source),
            "--source-language",
            "zh-CN",
            "--target-language",
            "en",
            "--review-output",
            str(review),
            "--output",
            str(alias),
        ]

        def unexpected_translate(*_args, **_kwargs):
            raise AssertionError("service must not be called for invalid output paths")

        monkeypatch.setattr(translation_cli, "translate_cues", unexpected_translate)
    else:
        project = _fake_translate(parse_srt(SOURCE_TEXT), "zh-CN", "en")
        project.source_path = source.resolve()
        project.save(review)
        arguments = [command, str(review), "--output", str(alias)]

    assert main(arguments) == 1
    assert source.read_text(encoding="utf-8") == SOURCE_TEXT
    assert alias.read_text(encoding="utf-8") == SOURCE_TEXT
    assert "不能覆盖" in capsys.readouterr().err
