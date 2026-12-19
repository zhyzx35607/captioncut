from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from captioncut.subtitles import parse_srt

ROOT = Path(__file__).resolve().parents[1]


def _merge(first: Path, second: Path, output: Path, offsets: str = "0,1.5") -> subprocess.CompletedProcess[str]:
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
            "merge-srt",
            str(first),
            str(second),
            "--offsets",
            offsets,
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


def test_srt_merge_cli_is_registered_and_shows_options() -> None:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    result = subprocess.run(
        [sys.executable, "-m", "captioncut", "merge-srt", "--help"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )

    assert result.returncode == 0
    assert "--offsets" in result.stdout
    assert "--output" in result.stdout
    assert "--preview" in result.stdout


def test_srt_merge_cli_applies_offsets_sorts_and_renumbers_without_overwriting(
    tmp_path: Path,
) -> None:
    first = tmp_path / "part-one.srt"
    second = tmp_path / "part-two.srt"
    output = tmp_path / "nested" / "merged.srt"
    first.write_text(
        "7\n00:00:02,000 --> 00:00:03,000\n后段\n\n"
        "19\n00:00:00,500 --> 00:00:01,000\n前段\n",
        encoding="utf-8",
    )
    second.write_text("42\n00:00:00,250 --> 00:00:00,750\n平移段\n", encoding="utf-8")

    result = _merge(first, second, output, "0,1")

    assert result.returncode == 0, result.stderr
    assert [(cue.start, cue.end, cue.text) for cue in parse_srt(output.read_text(encoding="utf-8"))] == [
        (0.5, 1, "前段"),
        (1.25, 1.75, "平移段"),
        (2, 3, "后段"),
    ]
    assert [block.splitlines()[0] for block in output.read_text(encoding="utf-8").strip().split("\n\n")] == [
        "1",
        "2",
        "3",
    ]
    assert "3 条字幕" in result.stdout
    original = first.read_text(encoding="utf-8")

    repeated = _merge(first, second, output, "0,1")

    assert repeated.returncode == 1
    assert "输出文件已存在" in repeated.stderr
    assert first.read_text(encoding="utf-8") == original
    assert len(list(output.parent.glob("*.srt"))) == 1


def test_srt_merge_cli_rejects_offset_count_mismatch_before_writing(tmp_path: Path) -> None:
    first = tmp_path / "first.srt"
    second = tmp_path / "second.srt"
    output = tmp_path / "merged.srt"
    valid_srt = "1\n00:00:00,000 --> 00:00:01,000\n字幕\n"
    first.write_text(valid_srt, encoding="utf-8")
    second.write_text(valid_srt, encoding="utf-8")

    result = _merge(first, second, output, "0")

    assert result.returncode == 1
    assert "偏移数量必须与输入 SRT 文件数量相同" in result.stderr
    assert not output.exists()
