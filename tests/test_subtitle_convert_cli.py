from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _convert(source: Path, target: Path) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    return subprocess.run(
        [sys.executable, "-m", "captioncut", "subtitle-convert", str(source), "-o", str(target)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


@pytest.mark.parametrize(
    ("source_name", "source_text", "target_name", "expected_text"),
    [
        (
            "captions.srt",
            "1\n00:00:01,125 --> 00:00:02,500\n第一行\n第二行\n\n"
            "2\n00:00:03,000 --> 00:00:04,250\nGoodbye\n",
            "captions.vtt",
            "WEBVTT\n\n"
            "00:00:01.125 --> 00:00:02.500\n第一行\n第二行\n\n"
            "00:00:03.000 --> 00:00:04.250\nGoodbye\n",
        ),
        (
            "captions.vtt",
            "WEBVTT\n\n"
            "cue-1\n00:00:01.125 --> 00:00:02.500\n第一行\n第二行\n\n"
            "00:00:03.000 --> 00:00:04.250\nGoodbye\n",
            "captions.srt",
            "1\n00:00:01,125 --> 00:00:02,500\n第一行\n第二行\n\n"
            "2\n00:00:03,000 --> 00:00:04,250\nGoodbye\n",
        ),
    ],
)
def test_subtitle_convert_cli_converts_both_directions(
    tmp_path: Path, source_name: str, source_text: str, target_name: str, expected_text: str
) -> None:
    source = tmp_path / source_name
    target = tmp_path / target_name
    source.write_text(source_text, encoding="utf-8")

    result = _convert(source, target)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert target.read_text(encoding="utf-8") == expected_text
    assert source.read_text(encoding="utf-8") == source_text


def test_subtitle_convert_cli_rejects_same_format_without_changing_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    source_text = "1\n00:00:00,000 --> 00:00:01,000\n字幕\n"
    source.write_text(source_text, encoding="utf-8")

    result = _convert(source, tmp_path / "copy.srt")

    assert result.returncode == 1
    assert "错误：" in result.stderr
    assert not (tmp_path / "copy.srt").exists()
    assert source.read_text(encoding="utf-8") == source_text


def test_subtitle_convert_cli_rejects_source_overwrite_without_changing_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    output_alias = tmp_path / "captions.vtt"
    source_text = "1\n00:00:00,000 --> 00:00:01,000\n字幕\n"
    source.write_text(source_text, encoding="utf-8")
    output_alias.symlink_to(source)

    result = _convert(source, output_alias)

    assert result.returncode == 1
    assert "输出字幕文件不能覆盖输入文件" in result.stderr
    assert source.read_text(encoding="utf-8") == source_text
