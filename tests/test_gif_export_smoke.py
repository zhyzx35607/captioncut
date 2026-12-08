from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from urllib.parse import quote
import urllib.request
from pathlib import Path


FIXTURE = Path(__file__).parent / "fixtures" / "sample.mp4"
ROOT = Path(__file__).resolve().parents[1]


def _python_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), env.get("PYTHONPATH", "")))
    )
    return env


def _probe(path: Path) -> dict[str, object]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,duration",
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


def _check_gif(path: Path, width: int, duration: float) -> None:
    metadata = _probe(path)
    stream = metadata["streams"][0]
    assert stream["width"] == width
    assert stream["height"] > 0
    actual_duration = float(metadata["format"]["duration"])
    assert abs(actual_duration - duration) < 0.3
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )


def test_cli_exports_real_gif_without_changing_source(tmp_path: Path) -> None:
    source_hash = hashlib.sha256(FIXTURE.read_bytes()).digest()
    help_result = subprocess.run(
        [sys.executable, "-m", "captioncut.gif_export", "--help"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=_python_env(),
    )
    assert "片段起始时间" in help_result.stdout

    output = tmp_path / "片段.gif"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut.gif_export",
            str(FIXTURE),
            "--output",
            str(output),
            "--start",
            "0.3",
            "--end",
            "1.1",
            "--width",
            "180",
            "--fps",
            "8",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=_python_env(),
    )

    assert output.is_file() and output.stat().st_size > 0
    _check_gif(output, width=180, duration=0.8)
    assert hashlib.sha256(FIXTURE.read_bytes()).digest() == source_hash


def test_local_web_exports_previews_and_downloads_real_gif(tmp_path: Path) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    workspace = tmp_path / "workspace"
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
            str(workspace),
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
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    page = response.read().decode("utf-8")
                break
            except OSError:
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)

        assert 'id="gifStartRange"' in page
        assert 'id="gifExportButton"' in page
        boundary = "captioncut-smoke-boundary"
        video_bytes = FIXTURE.read_bytes()
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="video"; filename="sample.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + video_bytes + f"\r\n--{boundary}--\r\n".encode()
        upload = urllib.request.Request(
            f"{base_url}/api/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(upload, timeout=10) as response:
            video_name = json.loads(response.read())["video"]

        outputs = []
        for index, (start, end) in enumerate(((0.3, 1.1), (1.2, 2.0)), start=1):
            request = urllib.request.Request(
                f"{base_url}/api/gif-export",
                data=json.dumps(
                    {"video": video_name, "start": start, "end": end, "width": 140, "fps": 7}
                ).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                result = json.loads(response.read())
            assert abs(float(result["duration"]) - (end - start)) < 1e-9
            assert result["width"] == 140
            outputs.append(result["output"])

            download_url = quote(f"{base_url}{result['url']}", safe=":/")
            with urllib.request.urlopen(download_url, timeout=10) as response:
                downloaded = response.read()
                assert response.headers.get_content_type() == "image/gif"
                assert response.headers.get("Content-Disposition", "").startswith("attachment;")
            preview_url = quote(f"{base_url}{result['preview_url']}", safe=":/")
            with urllib.request.urlopen(preview_url, timeout=10) as response:
                preview = response.read()
                assert response.headers.get_content_type() == "image/gif"
                assert response.headers.get("Cache-Control") == "no-store"
            assert preview == downloaded
            gif = tmp_path / f"downloaded-{index}.gif"
            gif.write_bytes(downloaded)
            assert len(downloaded) == result["size_bytes"]
            _check_gif(gif, width=140, duration=end - start)

        assert outputs[0] != outputs[1]
    finally:
        server.terminate()
        server.wait(timeout=5)
