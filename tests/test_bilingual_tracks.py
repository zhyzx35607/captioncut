from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.bilingual_tracks import BilingualTrack
from captioncut.subtitles import SubtitleCue, parse_srt
from captioncut.video.render import render_video


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sample.mp4"


def _frame(path: Path, second: float) -> bytes:
    return subprocess.check_output(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(second),
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
    )


def test_align_correct_switch_and_write_combined_srt_without_changing_sources(
    tmp_path: Path,
) -> None:
    primary = tmp_path / "原文.srt"
    secondary = tmp_path / "译文.srt"
    primary.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n你好\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\n欢迎回来\n",
        encoding="utf-8",
    )
    secondary.write_text(
        "1\n00:00:00,700 --> 00:00:01,400\nHello\n\n"
        "2\n00:00:03,200 --> 00:00:04,000\nWelcome back\n",
        encoding="utf-8",
    )
    original_primary = primary.read_bytes()
    original_secondary = secondary.read_bytes()

    track = BilingualTrack.from_files(primary, secondary)
    assert track.pairs == {0: 0}
    assert [row.matched for row in track.rows] == [True, False, False]

    track.pair(1, 1)
    assert track.pairs == {0: 0, 1: 1}
    assert track.visible_cues("primary") == [
        SubtitleCue(0.5, 1.5, "你好"),
        SubtitleCue(2, 3, "欢迎回来"),
    ]
    assert track.visible_cues("secondary") == [
        SubtitleCue(0.7, 1.4, "Hello"),
        SubtitleCue(3.2, 4, "Welcome back"),
    ]
    assert track.visible_cues("bilingual") == [
        SubtitleCue(0.5, 1.5, "你好\nHello"),
        SubtitleCue(2, 4, "欢迎回来\nWelcome back"),
    ]

    merged = tmp_path / "双语.srt"
    track.write_srt(merged)
    assert parse_srt(merged.read_text(encoding="utf-8")) == track.visible_cues("bilingual")
    assert primary.read_bytes() == original_primary
    assert secondary.read_bytes() == original_secondary


def test_ffmpeg_exports_bilingual_video_and_burns_both_lines(tmp_path: Path) -> None:
    primary = tmp_path / "原文.srt"
    secondary = tmp_path / "译文.srt"
    primary.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\n你好世界\n", encoding="utf-8"
    )
    secondary.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\nHello world\n", encoding="utf-8"
    )
    originals = (primary.read_bytes(), secondary.read_bytes())
    output = tmp_path / "双语成片.mp4"
    merged = tmp_path / "双语.srt"
    baseline = tmp_path / "无字幕.mp4"

    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), env.get("PYTHONPATH", "")))
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "render",
            str(FIXTURE),
            "--subtitles",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--subtitle-mode",
            "bilingual",
            "--output",
            str(output),
            "--srt-output",
            str(merged),
            "--font-size",
            "22",
            "--position",
            "20",
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=env,
    )
    render_video(FIXTURE, [], baseline, font_size=22, position=20)

    assert parse_srt(merged.read_text(encoding="utf-8")) == [
        SubtitleCue(0.5, 2.0, "你好世界\nHello world")
    ]
    assert (primary.read_bytes(), secondary.read_bytes()) == originals
    metadata = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(output),
            ],
            text=True,
        )
    )
    assert float(metadata["format"]["duration"]) == pytest.approx(3.0, abs=0.15)

    plain = _frame(baseline, 0.9)
    rendered = _frame(output, 0.9)
    width, height = 320, 180
    assert len(plain) == len(rendered) == width * height * 3
    # The two ASS text lines occupy separate vertical bands; both must change
    # relative to an otherwise identical FFmpeg render with no subtitle cues.
    for top, bottom in ((90, 123), (124, 150)):
        changed = sum(
            abs(plain[offset] - rendered[offset]) > 20
            for y in range(top, bottom)
            for offset in range(y * width * 3, (y + 1) * width * 3)
        )
        assert changed > 100

