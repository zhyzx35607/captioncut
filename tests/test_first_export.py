from __future__ import annotations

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

import pytest

from captioncut.first_export import SAMPLE_SUBTITLES, generate_sample
from captioncut.subtitles import parse_srt
from captioncut.video.render import VideoError


ROOT = Path(__file__).resolve().parents[1]


def test_sample_generator_creates_decodable_h264_aac_and_matching_subtitles(
    tmp_path: Path,
) -> None:
    video = tmp_path / "first-export.mp4"
    subtitles = tmp_path / "first-export.srt"

    actual_video, actual_subtitles = generate_sample(video, subtitles)

    assert actual_video == video.resolve()
    assert actual_subtitles == subtitles.resolve()
    assert subtitles.read_text(encoding="utf-8") == SAMPLE_SUBTITLES
    assert parse_srt(SAMPLE_SUBTITLES) == parse_srt(
        (ROOT / "examples/first-export/sample.srt").read_text(encoding="utf-8")
    )
    metadata = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name,width,height,sample_rate",
                "-show_entries",
                "format=duration,format_name",
                "-of",
                "json",
                str(video),
            ],
            text=True,
        )
    )
    video_stream = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
    audio_stream = next(stream for stream in metadata["streams"] if stream["codec_type"] == "audio")
    assert video_stream["codec_name"] == "h264"
    assert (video_stream["width"], video_stream["height"]) == (960, 540)
    assert audio_stream["codec_name"] == "aac"
    assert audio_stream["sample_rate"] == "48000"
    assert 7.9 <= float(metadata["format"]["duration"]) <= 8.1
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(video), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )


def test_sample_generator_rejects_invalid_suffixes(tmp_path: Path) -> None:
    with pytest.raises(VideoError, match=r"\.mp4"):
        generate_sample(tmp_path / "sample.mov")
    with pytest.raises(VideoError, match=r"\.srt"):
        generate_sample(tmp_path / "sample.mp4", tmp_path / "captions.txt")


def test_web_example_endpoint_creates_and_preserves_starter_project(tmp_path: Path) -> None:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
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
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def json_request(path: str, data: dict[str, object] | None = None) -> dict[str, object]:
        body = None if data is None else json.dumps(data).encode("utf-8")
        headers = {} if body is None else {"Content-Type": "application/json"}
        method = "GET" if body is None else "POST"
        request = urllib.request.Request(base + path, data=body, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())

    try:
        deadline = time.monotonic() + 10
        while True:
            assert server.poll() is None, "CaptionCut server exited before becoming ready"
            try:
                with urllib.request.urlopen(base, timeout=1):
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        example = json_request("/api/example", {})
        assert example["video"] == "captioncut-example.mp4"
        video = workspace / "uploads" / example["video"]
        assert video.is_file() and video.stat().st_size > 1000
        project_path = f"/api/project?video={quote(str(example['video']))}"
        project = json_request(project_path)
        expected_cues = parse_srt(SAMPLE_SUBTITLES)
        assert project["segments"] == [
            {"start": cue.start, "end": cue.end, "text": cue.text} for cue in expected_cues
        ]
        project["name"] = "我的首次导出"
        project["segments"][0]["text"] = "我已经修改过的字幕"
        saved = json_request("/api/project", project)

        repeated = json_request("/api/example", {})
        reopened = json_request(project_path)
        assert repeated["video"] == example["video"]
        assert reopened["name"] == saved["name"]
        assert reopened["segments"][0]["text"] == "我已经修改过的字幕"
    finally:
        server.terminate()
        server.wait(timeout=10)
