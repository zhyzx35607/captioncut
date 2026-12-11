from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from captioncut.cli import main


def _spoken_video(path: Path) -> None:
    graph = ";".join(
        [
            "sine=frequency=440:sample_rate=44100:duration=1,volume=0.35,pan=stereo|c0=c0|c1=c0[tone1]",
            "anullsrc=channel_layout=stereo:sample_rate=44100:duration=2[silence1]",
            "sine=frequency=660:sample_rate=44100:duration=1,volume=0.35,pan=stereo|c0=c0|c1=c0[tone2]",
            "anullsrc=channel_layout=stereo:sample_rate=44100:duration=2[silence2]",
            "sine=frequency=880:sample_rate=44100:duration=1,volume=0.35,pan=stereo|c0=c0|c1=c0[tone3]",
            "[tone1][silence1][tone2][silence2][tone3]concat=n=5:v=0:a=1[audio]",
        ]
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x203040:s=320x180:r=24:d=7",
            "-filter_complex", graph,
            "-map", "0:v:0", "-map", "[audio]", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        capture_output=True,
    )


def _duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(json.loads(result.stdout)["format"]["duration"])


def test_cli_detects_two_gaps_keeps_one_and_exports_playable_video(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("此冒烟测试需要 FFmpeg 和 ffprobe")

    source = tmp_path / "讲话与两段静音.mp4"
    plan_path = tmp_path / "静音计划.json"
    output = tmp_path / "保留一段静音.mp4"
    _spoken_video(source)
    source_duration = _duration(source)

    assert main([
        "silence-cut", str(source), "--noise-db", "-35", "--min-duration", "1.5",
        "--keep-before", "0.25", "--keep-after", "0.4",
        "--plan-output", str(plan_path), "--dry-run",
    ]) == 0
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert len(plan["segments"]) == 2
    assert plan["keep_before"] == 0.25
    assert plan["keep_after"] == 0.4
    assert all(1.0 < segment["duration"] < 1.5 for segment in plan["segments"])
    removed_duration = plan["segments"][0]["duration"]
    plan["segments"][1]["remove"] = False
    plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    assert main(["silence-cut", str(source), "--segments", str(plan_path), "-o", str(output)]) == 0
    output_duration = _duration(output)
    assert abs(source_duration - output_duration - removed_duration) < 0.2
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )
