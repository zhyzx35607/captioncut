import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from captioncut.subtitles import SubtitleCue, parse_srt, read_vtt


def test_browser_offset_preview_and_srt_vtt_exports(tmp_path):
    from playwright.sync_api import sync_playwright

    root = Path(__file__).parents[1]
    source_video = root / "tests" / "fixtures" / "sample.mp4"
    subtitles = tmp_path / "offset-captions.srt"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:01,500\nOffset preview\n",
        encoding="utf-8",
    )

    port_socket = socket.socket()
    port_socket.bind(("127.0.0.1", 0))
    port = port_socket.getsockname()[1]
    port_socket.close()
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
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
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"

    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut server exited before becoming ready")
            try:
                with urllib.request.urlopen(base, timeout=1) as response:
                    assert b"CaptionCut" in response.read()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                page.goto(base, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source_video))
                page.wait_for_function(
                    "() => document.querySelector('#video').readyState >= 2"
                )
                page.locator("#subtitleFile").set_input_files(str(subtitles))
                page.wait_for_function(
                    "() => document.querySelectorAll('#segments .segment').length === 1"
                )

                page.locator("#offset").fill("0.5")
                page.wait_for_function(
                    "() => document.querySelector('#captionPreview').textContent === ''"
                )
                page.locator("#video").evaluate(
                    "video => { video.currentTime = 1.75; }"
                )
                page.wait_for_function(
                    "() => document.querySelector('#captionPreview').textContent === 'Offset preview'"
                )
                _download_and_assert(
                    page, tmp_path, "srt", [SubtitleCue(1.5, 2.0, "Offset preview")]
                )
                _download_and_assert(
                    page, tmp_path, "vtt", [SubtitleCue(1.5, 2.0, "Offset preview")]
                )

                page.locator("#offset").fill("-0.25")
                page.wait_for_function(
                    "() => document.querySelector('#captionPreview').textContent === ''"
                )
                page.locator("#video").evaluate("video => { video.currentTime = 0.9; }")
                page.wait_for_function(
                    "() => document.querySelector('#captionPreview').textContent === 'Offset preview'"
                )
                _download_and_assert(
                    page, tmp_path, "srt", [SubtitleCue(0.75, 1.25, "Offset preview")]
                )
                _download_and_assert(
                    page, tmp_path, "vtt", [SubtitleCue(0.75, 1.25, "Offset preview")]
                )
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


def _download_and_assert(page, directory, format_name, expected_cues):
    page.locator("#subtitleExportFormat").select_option(format_name)
    with page.expect_download() as download_info:
        page.locator("#exportSrt").click()
    download = download_info.value
    assert download.suggested_filename.endswith(f".{format_name}")
    output = directory / download.suggested_filename
    download.save_as(output)
    actual_cues = (
        parse_srt(output.read_text(encoding="utf-8"))
        if format_name == "srt"
        else read_vtt(output)
    )
    assert actual_cues == expected_cues
