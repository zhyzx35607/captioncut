from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

import pytest

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "examples" / "region_blur" / "generate_sample.py"


def _json_post(url: str, data: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def _probe(path: Path) -> dict[str, object]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _gray_variance(
    path: Path,
    rectangle: tuple[int, int, int, int],
    timestamp: float | None = None,
) -> float:
    width, height, x, y = rectangle
    command = ["ffmpeg", "-v", "error"]
    if timestamp is not None:
        command.extend(["-ss", str(timestamp)])
    command.extend(
        [
            "-i",
            str(path),
            "-vf",
            f"crop={width}:{height}:{x}:{y},format=gray",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ]
    )
    pixels = subprocess.run(command, check=True, capture_output=True).stdout
    mean = sum(pixels) / len(pixels)
    return sum((pixel - mean) ** 2 for pixel in pixels) / len(pixels)


def test_fixed_and_timed_regions_preview_and_export_real_video(tmp_path: Path) -> None:
    source = tmp_path / "original.mp4"
    subprocess.run(
        [sys.executable, str(GENERATOR), "--output", str(source)],
        check=True,
        capture_output=True,
        text=True,
    )
    original_hash = hashlib.sha256(source.read_bytes()).digest()
    regions = [
        {"x": 32, "y": 110, "width": 270, "height": 60, "start": 0, "end": 3, "strength": 16},
        {"x": 338, "y": 110, "width": 270, "height": 60, "start": 1, "end": 2, "strength": 16},
    ]

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), environment.get("PYTHONPATH", "")))
    )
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
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                pytest.fail("CaptionCut 服务未能启动")
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    assert "region-blur.js" in response.read().decode()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("CaptionCut 服务启动超时")
                time.sleep(0.1)

        boundary = "----CaptionCutRegionBlurBoundary"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="original.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + source.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        upload = urllib.request.Request(
            f"{base_url}/api/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(upload, timeout=15) as response:
            uploaded = json.loads(response.read())
        uploaded_video = tmp_path / "workspace" / "uploads" / uploaded["video"]

        for endpoint, extra in (
            ("export", {"regions": [{**regions[0], "start": 2, "end": 1}]}),
            ("export", {"regions": [{**regions[0], "x": 639}]}),
            ("preview", {"timestamp": 3}),
        ):
            with pytest.raises(urllib.error.HTTPError) as error:
                _json_post(
                    f"{base_url}/api/region-blur/{endpoint}",
                    {"video": uploaded["video"], "regions": regions, **extra},
                )
            assert error.value.code == 400
            assert json.loads(error.value.read())["error"]

        preview_info = _json_post(
            f"{base_url}/api/region-blur/preview",
            {"video": uploaded["video"], "timestamp": 1.5, "regions": regions},
        )
        preview = tmp_path / "preview.jpg"
        with urllib.request.urlopen(urljoin(base_url, preview_info["url"]), timeout=30) as response:
            preview.write_bytes(response.read())
        assert _probe(preview)["streams"][0]["width"] == 640

        export_info = _json_post(
            f"{base_url}/api/region-blur/export",
            {"video": uploaded["video"], "regions": regions},
        )
        output = tmp_path / "region-blur.mp4"
        with urllib.request.urlopen(urljoin(base_url, export_info["url"]), timeout=60) as response:
            output.write_bytes(response.read())

        metadata = _probe(output)
        video = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
        assert (video["width"], video["height"]) == (640, 360)
        assert float(metadata["format"]["duration"]) == pytest.approx(3, abs=0.15)
        assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"], check=True)

        # The first box is blurred for the whole clip; the second only from 1s to 2s.
        first_box = (270, 60, 32, 110)
        timed_box = (270, 60, 338, 110)
        for timestamp in (0.5, 2.5):
            assert _gray_variance(output, first_box, timestamp) < 1_000
            assert _gray_variance(output, timed_box, timestamp) > 2_000
        assert _gray_variance(output, timed_box, 1.5) < 1_000
        assert _gray_variance(preview, timed_box) < 1_000
        assert hashlib.sha256(uploaded_video.read_bytes()).digest() == original_hash
        assert hashlib.sha256(source.read_bytes()).digest() == original_hash
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
