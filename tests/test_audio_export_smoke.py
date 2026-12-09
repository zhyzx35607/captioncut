from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen

import pytest


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "sample.mp4"


def _python_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), env.get("PYTHONPATH", "")))
    )
    return env


def _assert_readable_audio(path: Path, codec: str) -> None:
    metadata = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_name",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    assert metadata["streams"][0]["codec_name"] == codec
    assert abs(float(metadata["format"]["duration"]) - 3.0) < 0.5
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )


@pytest.mark.parametrize(
    ("audio_format", "extension", "codec"),
    (("wav", "wav", "pcm_s16le"), ("mp3", "mp3", "mp3"), ("aac", "m4a", "aac")),
)
def test_cli_exports_readable_audio_in_common_formats(
    tmp_path: Path, audio_format: str, extension: str, codec: str
) -> None:
    output = tmp_path / f"extracted.{extension}"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "audio-export",
            str(FIXTURE),
            "-o",
            str(output),
            "--format",
            audio_format,
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=_python_env(),
    )

    assert output.is_file() and output.stat().st_size > 0
    _assert_readable_audio(output, codec)


def test_cli_batch_exports_video_directory_to_output_directory(tmp_path: Path) -> None:
    inputs = tmp_path / "clips"
    inputs.mkdir()
    for name in ("first.mp4", "second.mp4"):
        (inputs / name).write_bytes(FIXTURE.read_bytes())
    output_dir = tmp_path / "audio"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "audio-export",
            str(inputs),
            "-o",
            str(output_dir) + os.sep,
            "--format",
            "wav",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=_python_env(),
    )

    for name in ("first.wav", "second.wav"):
        output = output_dir / name
        assert output.is_file() and output.stat().st_size > 0
        _assert_readable_audio(output, "pcm_s16le")


def test_web_audio_info_and_export_round_trip(tmp_path: Path) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "captioncut",
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workspace",
            str(tmp_path / "workspace"),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=_python_env(),
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                with urlopen(base_url, timeout=0.5) as response:
                    response.read(1)
                break
            except OSError:
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)

        boundary = "captioncut-audio-smoke"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="sample.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + FIXTURE.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        upload = Request(
            urljoin(base_url, "/api/upload"),
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urlopen(upload, timeout=10) as response:
            video = json.loads(response.read())["video"]

        def post_json(path: str, value: dict[str, str]) -> dict[str, object]:
            request = Request(
                urljoin(base_url, path),
                data=json.dumps(value).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=30) as response:
                return json.loads(response.read())

        info = post_json("/api/audio/info", {"video": video})
        assert abs(float(info["duration"]) - 3.0) < 0.1
        result = post_json("/api/audio/export", {"video": video, "format": "mp3"})
        assert result["format"] == "mp3"
        assert abs(float(result["duration"]) - float(info["duration"])) < 1e-6

        download = urlopen(urljoin(base_url, str(result["url"])), timeout=10)
        with download:
            audio = tmp_path / str(result["name"])
            audio.write_bytes(download.read())
        assert audio.is_file() and audio.stat().st_size > 0
        _assert_readable_audio(audio, "mp3")
    finally:
        server.terminate()
        server.wait(timeout=5)
