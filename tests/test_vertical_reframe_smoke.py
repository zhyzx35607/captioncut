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

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _post_json(url: str, value: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(value).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def test_web_vertical_reframe_exports_decodable_video_without_changing_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "original-wide.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=24:duration=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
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
                pytest.fail("CaptionCut 网页服务未能启动")
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    assert "text/html" in response.headers["Content-Type"]
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("CaptionCut 网页服务启动超时")
                time.sleep(0.1)

        boundary = "----CaptionCutVerticalReframeSmoke"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="original-wide.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + source.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        upload = urllib.request.Request(
            f"{base_url}/api/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(upload, timeout=15) as response:
            video = json.loads(response.read())["video"]

        settings = {
            "video": video,
            "aspect_ratio": "9:16",
            "horizontal": 80,
            "vertical": 50,
        }
        geometry = _post_json(f"{base_url}/api/reframe/info", settings)
        assert geometry["source_width"] == 640
        assert geometry["source_height"] == 360
        assert geometry["x"] > 0
        assert geometry["x"] + geometry["crop_width"] <= geometry["source_width"]
        exported = _post_json(f"{base_url}/api/reframe/export", settings)
        with urllib.request.urlopen(f"{base_url}{exported['url']}", timeout=30) as response:
            output = tmp_path / "vertical.mp4"
            output.write_bytes(response.read())

        metadata = json.loads(
            subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    str(output),
                ],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
        stream = metadata["streams"][0]
        assert (stream["width"], stream["height"]) == (
            geometry["output_width"],
            geometry["output_height"],
        )
        assert stream["width"] * 16 == stream["height"] * 9
        assert float(metadata["format"]["duration"]) == pytest.approx(1.5, abs=0.15)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"],
            check=True,
            capture_output=True,
        )
        assert hashlib.sha256(source.read_bytes()).hexdigest() == source_digest
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
