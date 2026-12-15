from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from captioncut.quote_clips import Segment, clip_quote_cues, export_quote_clips
from captioncut.subtitles import SubtitleCue, parse_srt, read_srt
from captioncut.video.render import ffprobe_duration

FIXTURE = Path(__file__).parent / "fixtures" / "sample.mp4"


def test_clip_quote_cues_intersects_and_rebases_timestamps() -> None:
    cues = [
        SubtitleCue(0.2, 0.8, "片段前半句"),
        SubtitleCue(0.9, 1.6, "跨越选段边界"),
        SubtitleCue(1.6, 2.0, "片段后半句"),
    ]

    clipped = clip_quote_cues(cues, 0.5, 1.8)

    assert [(cue.start, cue.end, cue.text) for cue in clipped] == [
        (pytest.approx(0.0), pytest.approx(0.3), "片段前半句"),
        (pytest.approx(0.4), pytest.approx(1.1), "跨越选段边界"),
        (pytest.approx(1.1), pytest.approx(1.3), "片段后半句"),
    ]


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要本机 FFmpeg"
)
def test_export_quote_clips_writes_playable_videos_and_matching_srt(tmp_path: Path) -> None:
    cues = [
        SubtitleCue(0.2, 0.8, "第一段字幕"),
        SubtitleCue(1.0, 2.0, "跨边界字幕"),
        SubtitleCue(1.8, 2.4, "第二段字幕"),
    ]
    clips = [Segment("第一句", 0.5, 1.25), Segment("第二句", 1.6, 2.7)]

    exported = export_quote_clips(FIXTURE, clips, cues, tmp_path / "金句")

    assert [Path(row["video"]).name for row in exported] == ["第一句.mp4", "第二句.mp4"]
    assert [ffprobe_duration(row["video"]) for row in exported] == pytest.approx(
        [0.75, 1.1], abs=0.08
    )
    assert read_srt(exported[0]["subtitle"]) == [
        SubtitleCue(0.0, 0.3, "第一段字幕"),
        SubtitleCue(0.5, 0.75, "跨边界字幕"),
    ]
    assert read_srt(exported[1]["subtitle"]) == [
        SubtitleCue(0.0, 0.4, "跨边界字幕"),
        SubtitleCue(0.2, 0.8, "第二段字幕"),
    ]

    for row in exported:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", row["video"], "-f", "null", "-"],
            check=True,
            capture_output=True,
        )


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要本机 FFmpeg"
)
def test_web_export_applies_subtitle_offset_to_video_and_srt(tmp_path: Path) -> None:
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

    def post(path: str, value: object) -> dict[str, object]:
        request = urllib.request.Request(
            base + path,
            json.dumps(value).encode(),
            {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.load(response)

    def fetch(path: str) -> bytes:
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

        boundary = "CaptionCutQuoteClipTest"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"样片.mp4\"\r\n"
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + FIXTURE.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        upload = urllib.request.Request(
            base + "/api/upload", body,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(upload, timeout=10) as response:
            video = json.load(response)["video"]

        try:
            post("/api/video/export", {
                "video": video,
                "segments": [{"start": 0.2, "end": 0.8, "text": "被负偏移移出视频的字幕"}],
                "offset": -1,
            })
        except urllib.error.HTTPError as error:
            assert error.code == 400
            assert "字幕偏移后没有可用字幕" in json.loads(error.read())["error"]
        else:
            raise AssertionError("网页导出不应静默丢弃被偏移出视频的全部字幕")

        result = post("/api/quote-clips/export", {
            "video": video,
            "segments": [
                {"start": 0.2, "end": 0.8, "text": "偏移后的第一句"},
                {"start": 0.9, "end": 1.8, "text": "偏移后的第二句"},
            ],
            "offset": 0.8,
            "clips": [{"name": "偏移验证", "start": 0.5, "end": 1.25}],
        })
        assert len(result["files"]) == 1
        file = result["files"][0]
        assert file["start"] == pytest.approx(1.3)
        assert file["end"] == pytest.approx(2.05)
        subtitle = parse_srt(fetch(file["subtitle_url"]).decode("utf-8"))
        assert [(cue.start, cue.end, cue.text) for cue in subtitle] == [
            (pytest.approx(0), pytest.approx(0.3), "偏移后的第一句"),
            (pytest.approx(0.4), pytest.approx(0.75), "偏移后的第二句"),
        ]
        video_path = tmp_path / str(file["name"])
        video_path.write_bytes(fetch(file["url"]))
        assert ffprobe_duration(video_path) == pytest.approx(0.75, abs=0.08)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(video_path), "-f", "null", "-"],
            check=True,
            capture_output=True,
        )
    finally:
        server.terminate()
        server.wait(timeout=10)
