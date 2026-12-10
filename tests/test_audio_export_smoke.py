from __future__ import annotations

import json
import math
import os
import socket
import struct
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


def _probe(path: Path) -> dict:
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height:format=duration",
        "-of", "json", str(path),
    ]))


def _assert_readable_audio(path: Path, codec: str) -> None:
    metadata = _probe(path)
    assert metadata["streams"] == [{"codec_name": codec, "codec_type": "audio"}]
    assert abs(float(metadata["format"]["duration"]) - 3.0) < 0.5
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )


def _assert_audio_fades(path: Path) -> None:
    decoded = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000",
        "-f", "s16le", "pipe:1",
    ])
    samples = [sample for (sample,) in struct.iter_unpack("<h", decoded)]

    def rms(start: float, end: float) -> float:
        selected = samples[int(start * 8000) : int(end * 8000)]
        return math.sqrt(sum(sample * sample for sample in selected) / len(selected))

    middle = rms(0.8, 1.0)
    assert rms(0.0, 0.1) < middle * 0.3
    assert rms(1.9, 2.0) < middle * 0.3


def _red_pixels(path: Path, second: float) -> int:
    frame = subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", str(second), "-i", str(path), "-frames:v", "1",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ])
    return sum(
        red > 100 and red > green * 1.5 and red > blue * 1.5
        for red, green, blue in struct.iter_unpack("BBB", frame)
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

        def post_json(path: str, value: dict[str, object]) -> dict:
            request = Request(
                urljoin(base_url, path),
                data=json.dumps(value).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=60) as response:
                return json.loads(response.read())

        def download(result: dict) -> Path:
            path = tmp_path / result["name"]
            with urlopen(urljoin(base_url, result["url"]), timeout=10) as response:
                path.write_bytes(response.read())
            return path

        info = post_json("/api/audio/info", {"video": video})
        assert abs(float(info["duration"]) - 3.0) < 0.1
        result = post_json("/api/audio/export", {"video": video, "format": "mp3"})
        assert result["format"] == "mp3"
        assert abs(float(result["duration"]) - float(info["duration"])) < 1e-6

        _assert_readable_audio(download(result), "mp3")

        fade = {
            "video": video,
            "start": 0.5,
            "end": 2.5,
            "audio_fade_in": 0.4,
            "audio_fade_out": 0.4,
        }
        preview = post_json("/api/audio-fade/preview", fade)
        preview_file = download(preview)
        preview_info = _probe(preview_file)
        assert preview_info["streams"] == [{"codec_name": "aac", "codec_type": "audio"}]
        assert abs(float(preview_info["format"]["duration"]) - 2.0) < 0.15
        _assert_audio_fades(preview_file)

        output_file = download(post_json("/api/video/export", {
            **fade,
            "segments": [{"start": 0.5, "end": 2.5, "text": "淡入淡出字幕"}],
            "style": {"font_family": "DejaVu Sans", "font_size": 42, "color": "#FF2020"},
        }))
        output_info = _probe(output_file)
        streams = {stream["codec_type"]: stream for stream in output_info["streams"]}
        assert set(streams) == {"audio", "video"}
        assert (streams["video"]["width"], streams["video"]["height"]) == (320, 180)
        assert abs(float(output_info["format"]["duration"]) - 2.0) < 0.15
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(output_file), "-f", "null", "-"],
            check=True,
        )
        _assert_audio_fades(output_file)
        assert _red_pixels(output_file, 0.75) > _red_pixels(FIXTURE, 1.25) + 50
        uploaded_source = tmp_path / "workspace" / "uploads" / video
        assert uploaded_source.read_bytes() == FIXTURE.read_bytes()
    finally:
        server.terminate()
        server.wait(timeout=5)
