from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.video.render import _ass_interval

ROOT = Path(__file__).resolve().parents[1]


def test_ass_interval_keeps_subcentisecond_cues_visible_after_rounding() -> None:
    assert _ass_interval(0.003, 0.004) == ("0:00:00.00", "0:00:00.01")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "captioncut", *args],
        check=True,
        text=True,
        capture_output=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )


def _frame(video: Path, second: float) -> bytes:
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(second),
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout


def test_render_exports_clipped_subtitles_and_burns_them(tmp_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "examples" / "generate_sample.py"),
            "--output",
            str(video),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    source_srt = tmp_path / "captions.srt"
    source_srt.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n字幕已经烧录\n\n"
        "2\n00:00:01,500 --> 00:00:02,500\n片段中段字幕\n\n"
        "3\n00:00:02,500 --> 00:00:04,000\n片段后段字幕\n\n"
        "4\n00:00:04,100 --> 00:00:05,000\n片段外字幕\n",
        encoding="utf-8",
    )
    output = tmp_path / "captioned.mp4"
    clipped_srt = tmp_path / "clipped.srt"
    _run(
        "render",
        str(video),
        "-s",
        str(source_srt),
        "-o",
        str(output),
        "--srt-output",
        str(clipped_srt),
        "--start",
        "1",
        "--end",
        "3",
        "--offset",
        "0.1",
    )

    assert output.is_file() and output.stat().st_size > 0
    assert clipped_srt.read_text(encoding="utf-8") == (
        "1\n00:00:00,000 --> 00:00:00,600\n字幕已经烧录\n\n"
        "2\n00:00:00,600 --> 00:00:01,600\n片段中段字幕\n\n"
        "3\n00:00:01,600 --> 00:00:02,000\n片段后段字幕\n"
    )

    duration = float(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    assert duration == pytest.approx(2, abs=0.12)

    unburned = tmp_path / "unburned.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            "1",
            "-i",
            str(video),
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "medium",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(unburned),
        ],
        check=True,
        capture_output=True,
    )
    rendered_frame = _frame(output, 0.3)
    plain_frame = _frame(unburned, 0.3)
    assert len(rendered_frame) == len(plain_frame)
    changed_bytes = sum(
        abs(rendered - plain) > 20 for rendered, plain in zip(rendered_frame, plain_frame)
    )
    assert changed_bytes > 1_000


def test_render_burns_subcentisecond_cue_into_first_frame(tmp_path: Path) -> None:
    video = tmp_path / "single-frame.mp4"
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
            "color=c=black:s=640x360:r=25:d=0.04",
            "-frames:v",
            "1",
            "-c:v",
            "libx264",
            "-crf",
            "0",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    source_srt = tmp_path / "subcentisecond.srt"
    source_srt.write_text(
        "1\n00:00:00,003 --> 00:00:00,004\n边界字幕\n",
        encoding="utf-8",
    )
    output = tmp_path / "captioned.mp4"
    _run("render", str(video), "-s", str(source_srt), "-o", str(output))

    source_frame = _frame(video, 0)
    rendered_frame = _frame(output, 0)
    assert len(rendered_frame) == len(source_frame)
    row_bytes = 640 * 3
    subtitle_region_start = 300 * row_bytes
    changed_bytes = sum(
        abs(rendered - source) > 20
        for rendered, source in zip(
            rendered_frame[subtitle_region_start:], source_frame[subtitle_region_start:]
        )
    )
    assert changed_bytes > 1_000


def test_render_refuses_to_overwrite_input_video(tmp_path: Path) -> None:
    video = ROOT / "tests" / "fixtures" / "sample.mp4"
    original_video = video.read_bytes()
    source_srt = tmp_path / "captions.srt"
    source_srt.write_text(
        "1\n00:00:00,250 --> 00:00:01,000\n保留原视频\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "render",
            str(video),
            "--subtitles",
            str(source_srt),
            "--output",
            str(video),
        ],
        check=False,
        text=True,
        capture_output=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )

    assert result.returncode == 1
    assert "不能覆盖输入视频" in result.stderr
    assert video.read_bytes() == original_video
