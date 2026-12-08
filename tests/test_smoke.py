from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["captioncut", *args], check=True, text=True, capture_output=True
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


def test_installed_cli_and_local_server() -> None:
    assert "render" in _run("--help").stdout
    assert "网页监听地址" in _run("serve", "--help").stdout

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    server = subprocess.Popen(
        ["captioncut", "serve", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if server.poll() is not None:
                stderr = server.stderr.read() if server.stderr else ""
                pytest.fail(f"captioncut serve 提前退出：{stderr}")
            try:
                with urlopen(f"http://127.0.0.1:{port}/", timeout=0.5) as response:
                    page = response.read().decode("utf-8")
                assert "字幕" in page
                return
            except (OSError, URLError):
                time.sleep(0.1)
        pytest.fail("captioncut serve 未能在 8 秒内提供网页")
    finally:
        server.terminate()
        server.wait(timeout=5)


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
