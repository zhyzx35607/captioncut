from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from captioncut.subtitles import parse_srt

ROOT = Path(__file__).resolve().parents[1]


def _wrap(source: Path, target: Path, *options: str) -> subprocess.CompletedProcess[str]:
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
            "subtitle-wrap",
            str(source),
            "--output",
            str(target),
            *options,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
        env=environment,
        check=False,
    )


def test_subtitle_wrap_cli_uses_default_limit_and_preserves_cues(tmp_path: Path) -> None:
    long_text = "字幕可读性测试" * 7
    original = (
        "1\r\n00:00:01,000 --> 00:00:02,000\r\n简短字幕\r\n\r\n"
        f"2\r\n00:00:03,000 --> 00:00:04,000\r\n{long_text}\r\n"
    )
    source = tmp_path / "原始字幕.srt"
    target = tmp_path / "换行字幕.srt"
    source.write_bytes(("\ufeff" + original).encode("utf-8"))

    result = _wrap(source, target)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "拆分 1 行字幕正文" in result.stdout
    assert "默认 42" not in result.stdout
    assert source.read_bytes() == ("\ufeff" + original).encode("utf-8")
    cues = parse_srt(target.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end) for cue in cues] == [(1, 2), (3, 4)]
    assert cues[0].text == "简短字幕"
    assert "".join(cues[1].text.splitlines()) == long_text
    assert len(cues[1].text.splitlines()) > 1
    assert all(len(line) <= 42 for line in cues[1].text.splitlines())


def test_subtitle_wrap_cli_counts_wrapped_body_lines_not_cues(tmp_path: Path) -> None:
    source = tmp_path / "source.srt"
    target = tmp_path / "wrapped.srt"
    source.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nabcdefgh\nijklmnop\n",
        encoding="utf-8",
    )

    result = _wrap(source, target, "--max-chars", "4")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "拆分 2 行字幕正文" in result.stdout
    assert "调整 1 条字幕" not in result.stdout


def test_subtitle_wrap_cli_accepts_custom_limit(tmp_path: Path) -> None:
    source = tmp_path / "source.srt"
    target = tmp_path / "wrapped.srt"
    source.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n一二三四五六七八九\n",
        encoding="utf-8",
    )

    result = _wrap(source, target, "--max-chars", "4")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "拆分 1 行字幕正文" in result.stdout
    assert "每行最多 4 个字符" in result.stdout
    cue = parse_srt(target.read_text(encoding="utf-8"))[0]
    assert "".join(cue.text.splitlines()) == "一二三四五六七八九"
    assert all(len(line) <= 4 for line in cue.text.splitlines())


def test_subtitle_wrap_cli_rejects_non_positive_limit_without_output(tmp_path: Path) -> None:
    source = tmp_path / "source.srt"
    target = tmp_path / "wrapped.srt"
    source.write_text("1\n00:00:00,000 --> 00:00:01,000\n字幕\n", encoding="utf-8")

    result = _wrap(source, target, "--max-chars", "0")

    assert result.returncode != 0
    assert "每行最大字符数必须为正整数" in result.stderr
    assert not target.exists()
