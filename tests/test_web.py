import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def test_local_editor_uploads_imports_and_exports_video(tmp_path):
    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    port_socket = socket.socket()
    port_socket.bind(("127.0.0.1", 0))
    port = port_socket.getsockname()[1]
    port_socket.close()
    root = Path(__file__).parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"

    def request(path, data=None, headers=None, timeout=10):
        return urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=headers or {}), timeout=timeout)

    def upload(path, filename, content_type, payload):
        boundary = "CaptionCutTestBoundary"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
        return json.load(request(path, body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}))

    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut server exited before becoming ready")
            try:
                page = request("/").read()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        assert b"CaptionCut" in page
        video = upload("/api/upload", "sample.mp4", "video/mp4", source.read_bytes())
        source_bytes = source.read_bytes()
        with request(video["url"], headers={"Range": "bytes=0-15"}) as response:
            assert response.status == 206
            assert response.read() == source_bytes[:16]
        with request(video["url"], headers={"Range": "bytes=-16"}) as response:
            assert response.status == 206
            assert response.read() == source_bytes[-16:]

        subtitles = upload(
            "/api/subtitles/import",
            "captions.srt",
            "application/x-subrip",
            b"1\n00:00:00,250 --> 00:00:01,750\nHTTP subtitle\n",
        )
        assert subtitles["segments"] == [{"start": 0.25, "end": 1.75, "text": "HTTP subtitle"}]

        result = json.load(request(
            "/api/video/export",
            json.dumps({"video": video["video"], "segments": subtitles["segments"], "end": 2.5}).encode(),
            {"Content-Type": "application/json"},
            timeout=60,
        ))
        with request(result["url"]) as response:
            output = tmp_path / "download.mp4"
            output.write_bytes(response.read())
        duration = float(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(output),
        ], text=True))
        assert 2.4 <= duration <= 2.6
    finally:
        server.terminate()
        server.wait(timeout=10)
