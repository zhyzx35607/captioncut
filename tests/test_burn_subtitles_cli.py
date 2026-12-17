from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAME_WIDTH = 320
FRAME_HEIGHT = 180


def _python_env(*, path: str | None = None) -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    if path is not None:
        environment["PATH"] = path
    return environment


def _create_source_video(path: Path) -> None:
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
            f"color=c=0x263746:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d=2",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _run_burn(
    video: Path,
    subtitles: Path,
    output: Path,
    *options: str,
    path: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "burn",
            str(video),
            "--subtitles",
            str(subtitles),
            "--output",
            str(output),
            *options,
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=_python_env(path=path),
        timeout=120,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _bright_pixel_count(video: Path) -> int:
    frame = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            "1",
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
        timeout=120,
    ).stdout
    assert len(frame) == FRAME_WIDTH * FRAME_HEIGHT * 3
    return sum(
        red > 180 and green > 180 and blue > 180
        for red, green, blue in zip(
            frame[0::3], frame[1::3], frame[2::3], strict=True
        )
    )


def test_burn_cli_exports_visible_subtitles_without_changing_inputs(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required for the burn CLI integration test")

    video = tmp_path / "source.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "burned.mp4"
    _create_source_video(video)
    subtitles.write_text(
        "1\n00:00:00,250 --> 00:00:01,750\nCAPTION BURN CHECK\n",
        encoding="utf-8",
    )
    video_hash = _sha256(video)
    subtitles_hash = _sha256(subtitles)

    result = _run_burn(
        video,
        subtitles,
        output,
        "--font-size",
        "28",
        "--color",
        "#FFFFFF",
        "--position-x",
        "50",
        "--position-y",
        "50",
    )

    assert result.returncode == 0, result.stderr
    assert f"字幕已烧录，视频已导出：{output}" in result.stdout
    assert output.is_file() and output.stat().st_size > 0
    metadata = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,width,height:format=duration",
                "-of",
                "json",
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    video_stream = next(
        stream for stream in metadata["streams"] if stream["codec_type"] == "video"
    )
    assert (video_stream["width"], video_stream["height"]) == (FRAME_WIDTH, FRAME_HEIGHT)
    assert float(metadata["format"]["duration"]) == pytest.approx(2, abs=0.15)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )
    assert _bright_pixel_count(video) < 10
    assert _bright_pixel_count(output) > 20
    assert _sha256(video) == video_hash
    assert _sha256(subtitles) == subtitles_hash


def test_burn_cli_reports_when_ffmpeg_is_missing_and_keeps_inputs(tmp_path: Path) -> None:
    ffprobe = shutil.which("ffprobe")
    if shutil.which("ffmpeg") is None or ffprobe is None:
        pytest.skip("FFmpeg and ffprobe are required to prepare the missing-binary test")

    video = tmp_path / "source.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "burned.mp4"
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "ffprobe").symlink_to(ffprobe)
    _create_source_video(video)
    subtitles.write_text(
        "1\n00:00:00,250 --> 00:00:01,750\nCAPTION BURN CHECK\n",
        encoding="utf-8",
    )
    video_hash = _sha256(video)
    subtitles_hash = _sha256(subtitles)

    result = _run_burn(video, subtitles, output, path=str(tools))

    assert result.returncode == 1
    assert "找不到 ffmpeg" in result.stderr
    assert "请先安装 FFmpeg 并确保它在 PATH 中" in result.stderr
    assert not output.exists()
    assert _sha256(video) == video_hash
    assert _sha256(subtitles) == subtitles_hash
