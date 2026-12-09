from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.subtitles import parse_srt


ROOT = Path(__file__).resolve().parents[1]


def test_chapters_cli_exports_two_clips_and_matching_subtitles(tmp_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x14273b:s=320x180:r=12:d=3",
            "-vf",
            "drawbox=x='20+20*sin(t)':y=50:w=100:h=80:color=0xf0b54a:t=fill",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subtitles = tmp_path / "chapters.srt"
    long_chapter_title = "第1章：" + "𐐀" * 80
    subtitles.write_text(
        f"1\n00:00:00,000 --> 00:00:01,500\n{long_chapter_title}\n\n"
        "2\n00:00:01,250 --> 00:00:01,750\n跨越分段边界的字幕\n\n"
        "3\n00:00:01,500 --> 00:00:02,100\n第2章：正文\n\n"
        "4\n00:00:02,250 --> 00:00:02,750\n细节内容\n",
        encoding="utf-8",
    )
    output_dir = tmp_path / "clips"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "chapters",
            str(video),
            "--subtitles",
            str(subtitles),
            "--output",
            str(output_dir),
            "--chapters",
            "--font-size",
            "24",
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )

    videos = sorted(output_dir.glob("*.mp4"))
    assert len(videos) == 2
    assert {path.with_suffix(".srt").name for path in videos} == {
        path.name for path in output_dir.glob("*.srt")
    }
    expected_subtitles = [
        [
            (0, 1.5, long_chapter_title),
            (1.25, 1.5, "跨越分段边界的字幕"),
        ],
        [
            (0, 0.25, "跨越分段边界的字幕"),
            (0, 0.6, "第2章：正文"),
            (0.75, 1.25, "细节内容"),
        ],
    ]
    for video_clip, expected_cues in zip(videos, expected_subtitles, strict=True):
        assert len(video_clip.stem.encode("utf-8")) <= 183
        metadata = json.loads(
            subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    str(video_clip),
                ],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
        assert float(metadata["format"]["duration"]) == pytest.approx(1.5, abs=0.12)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(video_clip), "-f", "null", "-"],
            check=True,
            capture_output=True,
        )

        cues = parse_srt(video_clip.with_suffix(".srt").read_text(encoding="utf-8"))
        assert [(cue.start, cue.end, cue.text) for cue in cues] == expected_cues
