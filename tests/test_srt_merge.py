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
from urllib.parse import urljoin

from captioncut.subtitles import SubtitleCue, merge_srt_parts, parse_srt


def test_merge_srt_parts_applies_offsets_and_sorts_the_timeline() -> None:
    merged = merge_srt_parts(
        [
            ([SubtitleCue(2, 3, "后段"), SubtitleCue(0.5, 1, "前段")], 0),
            ([SubtitleCue(0.25, 0.75, "平移段")], 1),
        ]
    )

    assert [(cue.start, cue.end, cue.text) for cue in merged] == [
        (0.5, 1, "前段"),
        (1.25, 1.75, "平移段"),
        (2, 3, "后段"),
    ]


def test_web_merge_returns_downloadable_srt_with_sorted_timeline_and_numbering(
    tmp_path: Path,
) -> None:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    root = Path(__file__).resolve().parents[1]
    base_url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "captioncut",
            "serve",
            "--port",
            str(port),
            "--workspace",
            str(tmp_path),
        ],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )

    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut server exited before becoming ready")
            try:
                with urllib.request.urlopen(base_url, timeout=1) as response:
                    assert response.status == 200
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        payload = {
            "parts": [
                {
                    "name": "第一段.srt",
                    "offset": 0,
                    "segments": [
                        {"start": 2, "end": 3, "text": "后段"},
                        {"start": 0.5, "end": 1, "text": "前段"},
                    ],
                },
                {
                    "name": "第二段.srt",
                    "offset": 1,
                    "segments": [{"start": 0.25, "end": 0.75, "text": "平移段"}],
                },
            ]
        }
        request = urllib.request.Request(
            f"{base_url}/api/subtitles/merge",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            result = json.load(response)

        assert result["count"] == 3
        assert [(segment["start"], segment["end"], segment["text"]) for segment in result["segments"]] == [
            (0.5, 1, "前段"),
            (1.25, 1.75, "平移段"),
            (2, 3, "后段"),
        ]
        with urllib.request.urlopen(urljoin(base_url, result["url"]), timeout=10) as response:
            downloaded_srt = response.read().decode("utf-8")
        assert downloaded_srt == result["srt"]
        assert [(cue.start, cue.end, cue.text) for cue in parse_srt(downloaded_srt)] == [
            (0.5, 1, "前段"),
            (1.25, 1.75, "平移段"),
            (2, 3, "后段"),
        ]
        assert [block.splitlines()[0] for block in downloaded_srt.strip().split("\n\n")] == [
            "1",
            "2",
            "3",
        ]
    finally:
        server.terminate()
        server.wait(timeout=10)
