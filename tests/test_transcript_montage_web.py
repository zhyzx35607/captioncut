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

from captioncut.subtitles import parse_srt


def test_web_montage_exports_video_and_remapped_subtitles(tmp_path):
    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    root = Path(__file__).parents[1]
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"

    def post(path, value):
        request = urllib.request.Request(
            base + path,
            json.dumps(value).encode(),
            {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.load(response)

    def post_error(path, value):
        request = urllib.request.Request(
            base + path,
            json.dumps(value).encode(),
            {"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(request, timeout=45)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)
        raise AssertionError(f"{path} 应拒绝会产生负起点的字幕偏移")

    def fetch(path):
        with urllib.request.urlopen(base + path, timeout=10) as response:
            return response.read()

    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                raise AssertionError("字幕编辑器未能启动")
            try:
                urllib.request.urlopen(base + "/", timeout=1).close()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        boundary = "CaptionCutMontageTest"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"样片.mp4\"\r\n"
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + source.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        upload = urllib.request.Request(
            base + "/api/upload", body,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(upload, timeout=10) as response:
            video = json.load(response)["video"]

        original_cues = [
            {"start": 0.2, "end": 0.6, "text": "第一句"},
            {"start": 0.9, "end": 1.3, "text": "第二句"},
            {"start": 1.8, "end": 2.2, "text": "第三句"},
            {"start": 0.1, "end": 0.2, "text": "偏移后位于视频外的未选字幕"},
        ]
        status, payload = post_error("/api/transcript-montage/export", {
            "video": video,
            "segments": original_cues,
            "selected_indices": [2, 0, 1],
            "offset": -0.3,
        })
        assert status == 400
        assert "第 1 条主字幕偏移后起点不能小于 0 秒" in payload["error"]

        unselected_negative_cues = [
            {"start": 0.3, "end": 0.6, "text": "第一句"},
            {"start": 0.9, "end": 1.3, "text": "第二句"},
            {"start": 1.8, "end": 2.2, "text": "第三句"},
            {"start": 0.1, "end": 0.2, "text": "偏移后位于视频外的未选字幕"},
        ]
        status, payload = post_error("/api/transcript-montage/export", {
            "video": video,
            "segments": unselected_negative_cues,
            "selected_indices": [2, 0, 1],
            "offset": -0.3,
        })
        assert status == 400
        assert "第 4 条主字幕偏移后起点不能小于 0 秒" in payload["error"]

        cues = [
            {"start": 0.3, "end": 0.6, "text": "第一句"},
            {"start": 0.9, "end": 1.3, "text": "第二句"},
            {"start": 1.8, "end": 2.2, "text": "第三句"},
            {"start": 0.7, "end": 0.8, "text": "不会进入成片的未选字幕"},
        ]
        result = post("/api/transcript-montage/export", {
            "video": video,
            "segments": cues,
            "selected_indices": [2, 0, 1],
            "offset": -0.3,
        })
        output = tmp_path / "montage.mp4"
        output.write_bytes(fetch(result["video"]["url"]))
        subtitle = parse_srt(fetch(result["subtitle"]["url"]).decode("utf-8"))
        duration = float(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(output),
        ], text=True))
        assert len(result["segments"]) == 3
        assert result["duration"] == pytest.approx(1.1)
        assert duration == pytest.approx(1.1, abs=0.12)
        assert [(cue.start, cue.end, cue.text) for cue in subtitle] == [
            (0.0, 0.3, "第一句"),
            (0.3, 0.7, "第二句"),
            (0.7, 1.1, "第三句"),
        ]
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"], check=True)
    finally:
        server.terminate()
        server.wait(timeout=10)
