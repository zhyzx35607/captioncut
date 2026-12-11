from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from captioncut.subtitles import parse_srt


ROOT = Path(__file__).resolve().parents[1]


def test_retime_cli_exports_mapped_subtitles_without_overwriting_source(tmp_path: Path) -> None:
    source = tmp_path / "漂移字幕.srt"
    output = tmp_path / "调整后.srt"
    original = (
        "1\n00:00:02,000 --> 00:00:03,000\n开头对白\n\n"
        "2\n00:00:07,000 --> 00:00:08,000\n中间对白\n\n"
        "3\n00:00:12,000 --> 00:00:13,000\n结尾对白\n"
    )
    source.write_text(original, encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "2",
            "--target-a",
            "3",
            "--source-b",
            "12",
            "--target-b",
            "15",
            "--output",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    result = parse_srt(output.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end) for cue in result] == [
        (3.0, 4.2),
        (9.0, 10.2),
        (15.0, 16.2),
    ]
    assert source.read_text(encoding="utf-8") == original
