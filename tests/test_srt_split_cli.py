from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.subtitles import parse_srt

ROOT = Path(__file__).resolve().parents[1]


def _split(source: Path, output_dir: Path, per_file: str | int) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "srt-split",
            str(source),
            "--per-file",
            str(per_file),
            "--output-dir",
            str(output_dir),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


def test_srt_split_cli_is_registered_and_shows_options() -> None:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    result = subprocess.run(
        [sys.executable, "-m", "captioncut", "srt-split", "--help"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )

    assert result.returncode == 0
    assert "--per-file" in result.stdout
    assert "--output-dir" in result.stdout


def test_srt_split_cli_exports_groups_and_preserves_cue_contents(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    source_text = (
        "1\n00:00:01,125 --> 00:00:02,500\n第一条\n第二行\n\n"
        "2\n00:00:03,000 --> 00:00:04,250\nSecond cue\n\n"
        "3\n00:00:05,000 --> 00:00:06,000\n第三条\n\n"
        "4\n00:00:07,000 --> 00:00:08,000\n第四条\n\n"
        "5\n00:00:09,000 --> 00:00:10,000\n第五条\n"
    )
    source.write_text(source_text, encoding="utf-8")
    output_dir = tmp_path / "parts"

    result = _split(source, output_dir, 2)

    assert result.returncode == 0, result.stderr
    assert [path.name for path in sorted(output_dir.glob("*.srt"))] == [
        "captions_part_001.srt",
        "captions_part_002.srt",
        "captions_part_003.srt",
    ]
    assert [
        [(cue.start, cue.end, cue.text) for cue in parse_srt(path.read_text(encoding="utf-8"))]
        for path in sorted(output_dir.glob("*.srt"))
    ] == [
        [(1.125, 2.5, "第一条\n第二行"), (3, 4.25, "Second cue")],
        [(5, 6, "第三条"), (7, 8, "第四条")],
        [(9, 10, "第五条")],
    ]
    assert source.read_text(encoding="utf-8") == source_text


def test_srt_split_cli_exports_one_file_at_exact_group_boundary(tmp_path: Path) -> None:
    source = tmp_path / "exact.srt"
    source.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n第一条\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\n第二条\n",
        encoding="utf-8",
    )
    output_dir = tmp_path / "parts"

    result = _split(source, output_dir, 2)

    assert result.returncode == 0, result.stderr
    assert [path.name for path in output_dir.iterdir()] == ["exact_part_001.srt"]
    assert parse_srt((output_dir / "exact_part_001.srt").read_text(encoding="utf-8")) == parse_srt(
        source.read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("per_file", [0, -1])
def test_srt_split_cli_rejects_non_positive_group_size_without_writing(
    tmp_path: Path, per_file: int
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text("1\n00:00:00,000 --> 00:00:01,000\n字幕\n", encoding="utf-8")
    output_dir = tmp_path / "parts"

    result = _split(source, output_dir, per_file)

    assert result.returncode != 0
    assert "每份字幕条数必须为正整数" in result.stderr
    assert not output_dir.exists()


def test_srt_split_cli_existing_output_prevents_all_writes(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n第一条\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\n第二条\n\n"
        "3\n00:00:02,000 --> 00:00:03,000\n第三条\n",
        encoding="utf-8",
    )
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    existing_output = output_dir / "captions_part_002.srt"
    existing_text = "keep this file unchanged\n"
    existing_output.write_text(existing_text, encoding="utf-8")

    result = _split(source, output_dir, 1)

    assert result.returncode == 1
    assert "输出文件已存在" in result.stderr
    assert sorted(path.name for path in output_dir.iterdir()) == ["captions_part_002.srt"]
    assert existing_output.read_text(encoding="utf-8") == existing_text
