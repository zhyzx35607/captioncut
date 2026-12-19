from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from captioncut.subtitles import parse_srt


def test_web_splits_srt_without_video_and_downloads_every_part(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    root = Path(__file__).resolve().parents[1]
    source = tmp_path / "five-cues.srt"
    source.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nFirst cue\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\nSecond cue\n\n"
        "3\n00:00:02,000 --> 00:00:03,000\nThird cue\n\n"
        "4\n00:00:03,000 --> 00:00:04,000\nFourth cue\n\n"
        "5\n00:00:04,000 --> 00:00:05,000\nFifth cue\n",
        encoding="utf-8",
    )
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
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
                with urllib.request.urlopen(base, timeout=1) as response:
                    assert response.status == 200
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                console_errors = []
                page_errors = []
                server_errors = []
                page.on(
                    "console",
                    lambda message: console_errors.append(message.text)
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on(
                    "response",
                    lambda response: server_errors.append(
                        f"{response.status} {response.url}"
                    )
                    if response.status >= 500
                    else None,
                )
                page.goto(base, wait_until="domcontentloaded")
                page.locator("#srtSplitFile").set_input_files(str(source))
                expect(page.locator("#srtSplitStatus")).to_contain_text("共 5 条字幕")
                assert page.locator("#videoFile").input_value() == ""
                page.locator("#srtSplitCount").fill("2")
                page.locator("#srtSplitButton").click()
                expect(page.locator("#srtSplitResults a")).to_have_count(3)
                expect(page.locator("#srtSplitStatus")).to_contain_text("生成 3 个文件")
                assert page.locator("#srtSplitResults li").all_inner_texts() == [
                    "five-cues_分割_001.srt\n2 条字幕",
                    "five-cues_分割_002.srt\n2 条字幕",
                    "five-cues_分割_003.srt\n1 条字幕",
                ]

                actual_groups = []
                for index, link in enumerate(page.locator("#srtSplitResults a").all(), 1):
                    with page.expect_download() as download_info:
                        link.click()
                    download = download_info.value
                    assert download.suggested_filename == f"five-cues_分割_{index:03d}.srt"
                    output = tmp_path / download.suggested_filename
                    download.save_as(output)
                    actual_groups.append(parse_srt(output.read_text(encoding="utf-8")))

                assert [len(group) for group in actual_groups] == [2, 2, 1]
                assert [
                    [(cue.start, cue.end, cue.text) for cue in group]
                    for group in actual_groups
                ] == [
                    [(0, 1, "First cue"), (1, 2, "Second cue")],
                    [(2, 3, "Third cue"), (3, 4, "Fourth cue")],
                    [(4, 5, "Fifth cue")],
                ]
                assert console_errors == []
                assert page_errors == []
                assert server_errors == []
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
