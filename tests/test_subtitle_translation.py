from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.subtitle_translation import TranslationProject
from captioncut.subtitles import SubtitleCue, parse_srt, read_srt


ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), environment.get("PYTHONPATH", "")))
    )
    return subprocess.run(
        [sys.executable, "-m", "captioncut", *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )


def _assert_cli_succeeded(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr


def test_translation_review_preview_edits_exports_and_protects_inputs(
    tmp_path: Path,
) -> None:
    source_path = tmp_path / "source.srt"
    source_path.write_text(
        "1\n00:00:00,500 --> 00:00:02,500\n你好世界\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\n再见\n",
        encoding="utf-8",
    )
    original_source = source_path.read_bytes()
    source_cues = read_srt(source_path)
    review_path = tmp_path / "review.json"
    project = TranslationProject(
        "zh-CN", "en", source_cues, ["Hello, world", "Goodbye"], source_path
    )
    project.save(review_path)
    initial_review = review_path.read_bytes()

    preview_output = tmp_path / "preview.srt"
    preview = _run_cli(
        "translation-review", str(review_path), "--output", str(preview_output)
    )
    _assert_cli_succeeded(preview)
    assert "原文：你好世界 | 译文：Hello, world" in preview.stdout
    assert review_path.read_bytes() == initial_review
    assert parse_srt(preview_output.read_text(encoding="utf-8")) == [
        SubtitleCue(0.5, 2.5, "Hello, world"),
        SubtitleCue(2, 3, "Goodbye"),
    ]

    secondary_output = tmp_path / "secondary.srt"
    edited = _run_cli(
        "translation-review",
        str(review_path),
        "--set",
        "1",
        "Temporary text",
        "--set",
        "1",
        "Hello again",
        "--set",
        "2",
        "Farewell\nfor now",
        "--output",
        str(secondary_output),
        "--mode",
        "secondary",
    )
    _assert_cli_succeeded(edited)
    saved_project = TranslationProject.load(review_path)
    assert saved_project.translations == ["Hello again", "Farewell\nfor now"]
    assert saved_project.source_cues == source_cues
    assert parse_srt(secondary_output.read_text(encoding="utf-8")) == [
        SubtitleCue(0.5, 2.5, "Hello again"),
        SubtitleCue(2, 3, "Farewell\nfor now"),
    ]

    bilingual_output = tmp_path / "bilingual.srt"
    bilingual = _run_cli(
        "translation-review",
        str(review_path),
        "--output",
        str(bilingual_output),
        "--mode",
        "bilingual",
    )
    _assert_cli_succeeded(bilingual)
    assert parse_srt(bilingual_output.read_text(encoding="utf-8")) == [
        SubtitleCue(0.5, 2.5, "你好世界\nHello again"),
        SubtitleCue(2, 3, "再见\nFarewell\nfor now"),
    ]

    unchanged_review = review_path.read_bytes()
    protected_output = tmp_path / "must-stay.txt"
    protected_output.write_text("keep this", encoding="utf-8")
    failed = _run_cli(
        "translation-review",
        str(review_path),
        "--set",
        "1",
        "Would change",
        "--set",
        "99",
        "Out of range",
        "--output",
        str(protected_output),
    )
    assert failed.returncode != 0
    assert review_path.read_bytes() == unchanged_review
    assert protected_output.read_text(encoding="utf-8") == "keep this"

    overwrite = _run_cli(
        "translation-review",
        str(review_path),
        "--set",
        "1",
        "Would overwrite",
        "--output",
        str(source_path),
    )
    assert overwrite.returncode != 0
    assert source_path.read_bytes() == original_source
    assert review_path.read_bytes() == unchanged_review


def test_translation_project_round_trip_preserves_overlap_pairing_and_timeline() -> None:
    cues = [SubtitleCue(0.5, 2.5, "first"), SubtitleCue(2, 3, "second")]
    project = TranslationProject("en", "fr", cues, ["premier", "deuxième"])

    restored = TranslationProject.from_dict(json.loads(json.dumps(project.to_dict())))

    assert restored.source_cues == cues
    assert restored.translations == ["premier", "deuxième"]
    assert restored.to_track().pairs == {0: 0, 1: 1}
    assert restored.to_track().visible_cues("secondary") == [
        SubtitleCue(0.5, 2.5, "premier"),
        SubtitleCue(2, 3, "deuxième"),
    ]

    before = list(restored.translations)
    with pytest.raises(IndexError):
        restored.edit(2, "out of range")
    with pytest.raises(ValueError):
        restored.edit(0, "  ")
    assert restored.translations == before
