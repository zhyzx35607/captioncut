from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.pipeline import PipelineError, export_video


FIXTURE = Path(__file__).parent / "fixtures" / "sample.mp4"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "captioncut", *args],
        check=True,
        text=True,
        capture_output=True,
    )


def test_smoke_generates_subtitles_and_burned_video(tmp_path: Path) -> None:
    output = tmp_path / "smoke"
    result = _run("smoke", "--fixture", str(FIXTURE), "--output", str(output))

    assert "冒烟验证完成" in result.stdout
    subtitle = output / "captions.srt"
    movie = output / "captioned.mp4"
    summary = output / "smoke.json"
    assert subtitle.is_file() and subtitle.read_text(encoding="utf-8").strip()
    assert movie.is_file() and movie.stat().st_size > 0
    payload = json.loads(summary.read_text(encoding="utf-8"))
    assert payload["status"] == "ok"
    assert payload["subtitles"] == str(subtitle)
    assert payload["output"] == str(movie)


def test_export_crops_and_burns_srt(tmp_path: Path) -> None:
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n测试字幕\n",
        encoding="utf-8",
    )
    output = tmp_path / "clip.mp4"
    _run(
        "export",
        str(FIXTURE),
        "--subtitles",
        str(subtitles),
        "--output",
        str(output),
        "--start",
        "0.5",
        "--end",
        "1.5",
    )
    assert output.is_file() and output.stat().st_size > 0


def test_export_rejects_overwriting_input_video(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(FIXTURE.read_bytes())
    original = source.read_bytes()

    with pytest.raises(PipelineError, match="不能与输入视频相同"):
        export_video(source, None, source, burn_subtitles=False)

    assert source.read_bytes() == original

