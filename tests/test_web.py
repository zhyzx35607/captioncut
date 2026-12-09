import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote


def _frame(video: Path, second: float) -> bytes:
    return subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(second),
            "-i", str(video), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout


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

    def request(path, data=None, headers=None, timeout=10, method=None):
        request = urllib.request.Request(base + path, data=data, headers=headers or {}, method=method)
        return urllib.request.urlopen(request, timeout=timeout)

    def json_request(path, value=None, method=None, timeout=10):
        data = None if value is None else json.dumps(value).encode()
        headers = {} if data is None else {"Content-Type": "application/json"}
        with request(path, data, headers, timeout=timeout, method=method) as response:
            return json.load(response)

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

        style = {
            "font_family": "DejaVu Sans",
            "font_size": 42,
            "color": "#FF2020",
            "outline_color": "#1020FF",
            "outline_width": 1.5,
            "background_color": "#102040",
            "background_opacity": 35,
            "position_x": 60,
            "position_y": 52,
        }
        saved_preset = json_request("/api/style-presets", {"name": "HTTP 样式", "style": style})["preset"]
        preset_path = f"/api/style-presets/{quote(saved_preset['id'], safe='')}"
        renamed_preset = json_request(preset_path, {"name": "已重命名样式"}, method="PATCH")["preset"]
        assert renamed_preset["name"] == "已重命名样式"
        assert renamed_preset["style"] == style

        project_data = {
            "video": video["video"],
            "name": "重载验证项目",
            "segments": subtitles["segments"],
            "offset": 0,
            "style": renamed_preset["style"],
        }
        saved_project = json_request("/api/project", project_data)
        project_path = f"/api/project?video={quote(video['video'])}"
        reopened_project = json_request(project_path)
        assert reopened_project == saved_project
        assert any(item["video"] == video["video"] for item in json_request("/api/projects")["projects"])

        result = json.load(request(
            "/api/video/export",
            json.dumps({
                "video": video["video"],
                "segments": reopened_project["segments"],
                "end": 2.5,
                "style": reopened_project["style"],
            }).encode(),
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
        source_frame = _frame(source, 0.75)
        rendered_frame = _frame(output, 0.75)
        red_source = sum(
            source_frame[index] > 100
            and source_frame[index] > source_frame[index + 1] * 1.5
            and source_frame[index] > source_frame[index + 2] * 1.5
            for index in range(0, len(source_frame), 3)
        )
        red_rendered = sum(
            rendered_frame[index] > 100
            and rendered_frame[index] > rendered_frame[index + 1] * 1.5
            and rendered_frame[index] > rendered_frame[index + 2] * 1.5
            for index in range(0, len(rendered_frame), 3)
        )
        assert red_rendered > red_source + 50

        json_request(preset_path, method="DELETE")
        assert all(item["id"] != saved_preset["id"] for item in json_request("/api/style-presets")["presets"])
    finally:
        server.terminate()
        server.wait(timeout=10)
