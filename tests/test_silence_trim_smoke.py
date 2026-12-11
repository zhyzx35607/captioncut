from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from captioncut.silence_cut import select_keep_segments
from captioncut.silence_trim import trim_silence_segments
from captioncut.silence_trimmer import detect_silence, export_kept_segments

ROOT = Path(__file__).resolve().parents[1]


def _duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(json.loads(result.stdout)["format"]["duration"])


def test_real_sample_keeps_configured_silence_edges_and_exports(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("此冒烟测试需要 FFmpeg 和 ffprobe")

    sample = ROOT / "examples/silence_trimmer/sample.mp4"
    source = tmp_path / "双音轨样例.mp4"
    output = tmp_path / "剪除一段静音.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(sample), "-f", "lavfi", "-i",
            f"sine=frequency=440:duration={_duration(sample)}",
            "-map", "0:v:0", "-map", "0:a:0", "-map", "1:a:0",
            "-metadata:s:a:0", "language=zho", "-metadata:s:a:1", "language=eng",
            "-c:v", "copy", "-c:a", "aac", "-shortest", str(source),
        ],
        check=True,
        capture_output=True,
    )
    detected = detect_silence(source, noise_db=-35, min_duration=1.5)
    removable = trim_silence_segments(detected, keep_before=0.25, keep_after=0.4)

    assert len(detected) >= 2
    assert len(removable) == len(detected)
    assert removable[0].start == pytest.approx(detected[0].start + 0.25)
    assert removable[0].end == pytest.approx(detected[0].end - 0.4)

    choices = [
        {"start": segment.start, "end": segment.end, "remove": index == 0}
        for index, segment in enumerate(removable)
    ]
    keep_segments = select_keep_segments(_duration(source), choices)
    export_kept_segments(source, output, keep_segments)

    assert output.is_file() and output.stat().st_size > 0
    assert _duration(output) == pytest.approx(
        _duration(source) - removable[0].duration, abs=0.35
    )
    streams = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=index:stream_tags=language",
         "-of", "json", str(output)],
        check=True,
        capture_output=True,
        text=True,
    )
    audio_streams = json.loads(streams.stdout)["streams"]
    assert len(audio_streams) == 2
    assert [stream["tags"]["language"] for stream in audio_streams] == ["zho", "eng"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-map", "0", "-f", "null", "-"],
        check=True,
        capture_output=True,
    )
