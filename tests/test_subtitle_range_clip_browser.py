"""在真实浏览器中按连续字幕范围导出并校验片段字幕时间。"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from captioncut.subtitles import read_srt
from captioncut.video.render import ffprobe_duration

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "examples" / "subtitle_chapters" / "original.mp4"
SUBTITLES = ROOT / "examples" / "chapters.srt"


def test_browser_exports_selected_subtitle_range_with_rebased_srt(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), environment.get("PYTHONPATH", "")))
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
    screenshot_directory = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    screenshot_directory.mkdir(parents=True, exist_ok=True)
    screenshot_prefix = f"captioncut-subtitle-range-{os.getpid()}-{time.time_ns()}"
    generated_screenshot = screenshot_directory / f"{screenshot_prefix}-generated.png"
    exported_screenshot = screenshot_directory / f"{screenshot_prefix}-exported.png"
    console_errors: list[str] = []
    page_errors: list[str] = []
    server_errors: list[str] = []

    try:
        deadline = time.monotonic() + 15
        while True:
            if server.poll() is not None:
                pytest.fail("CaptionCut 服务未能启动")
            try:
                with urllib.request.urlopen(base_url, timeout=1) as response:
                    assert response.status == 200
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("CaptionCut 服务启动超时")
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                page.set_default_timeout(15000)
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on(
                    "console",
                    lambda message: console_errors.append(message.text)
                    if message.type == "error"
                    else None,
                )
                page.on(
                    "response",
                    lambda response: server_errors.append(f"{response.status} {response.url}")
                    if response.status >= 500
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(VIDEO))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.wait_for_function(
                    "() => document.querySelector('#status').textContent.includes('已导入 original.mp4')"
                )
                page.locator("#subtitleFile").set_input_files(str(SUBTITLES))
                page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 5")
                page.wait_for_function(
                    "() => document.querySelector('#status').textContent.includes('共 5 条字幕')"
                )

                page.locator("#captionSearchInput").fill("画")
                page.wait_for_function(
                    "() => document.querySelector('#captionSearchStatus').textContent.includes('命中 2 条')"
                )
                results = page.locator(".caption-search-result")
                assert results.count() == 2
                assert [results.nth(index).get_attribute("data-index") for index in range(2)] == [
                    "0",
                    "1",
                ]
                checkboxes = page.locator("#captionSearchResults .quote-clip-select")
                assert checkboxes.count() == 2
                checkboxes.nth(0).check()
                checkboxes.nth(1).check()
                page.locator("#quoteClipCreate").click()
                clips = page.locator("#quoteClipList .quote-clip-item")
                assert clips.count() == 1, "两条连续字幕应组成同一个片段"
                start_input = clips.nth(0).get_by_role("spinbutton", name="第 1 段片段起点")
                end_input = clips.nth(0).get_by_role("spinbutton", name="第 1 段片段终点")
                assert start_input.input_value() == "0.00"
                assert end_input.input_value() == "3.00"
                print("Generated subtitle range: 0.00–3.00 seconds")
                page.locator(".caption-search").screenshot(path=generated_screenshot)
                print(f"Generated-range screenshot: {generated_screenshot}")

                start_input.fill("0.4")
                end_input.fill("2.4")
                page.locator("#quoteClipExport").click()
                page.wait_for_function(
                    "() => document.querySelector('#quoteClipStatus').textContent.includes('已导出 1 个 MP4')",
                    timeout=60000,
                )
                exported_rows = page.locator(".quote-clip-export-item")
                assert exported_rows.count() == 1
                exported_row = exported_rows.nth(0)
                video_link = exported_row.get_by_role("link", name="下载 MP4")
                subtitle_link = exported_row.get_by_role("link", name="下载 SRT")
                assert video_link.get_attribute("href")
                assert subtitle_link.get_attribute("href")
                with page.expect_download() as download_info:
                    video_link.click()
                video_download = download_info.value
                exported_video = tmp_path / video_download.suggested_filename
                video_download.save_as(exported_video)
                with page.expect_download() as download_info:
                    subtitle_link.click()
                subtitle_download = download_info.value
                exported_subtitle = tmp_path / subtitle_download.suggested_filename
                subtitle_download.save_as(exported_subtitle)
                assert start_input.input_value() == "0.4"
                assert end_input.input_value() == "2.4"
                page.locator(".caption-search").screenshot(path=exported_screenshot)
                print(f"Exported-range screenshot: {exported_screenshot}")
                print(f"Downloaded MP4: {exported_video}")
                print(f"Downloaded SRT: {exported_subtitle}")

                duration = ffprobe_duration(exported_video)
                assert duration == pytest.approx(2.0, abs=0.12)
                decoded = subprocess.run(
                    ["ffmpeg", "-v", "error", "-xerror", "-i", str(exported_video), "-f", "null", "-"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                assert not decoded.stderr, decoded.stderr
                cues = read_srt(exported_subtitle)
                assert [(cue.text, cue.start, cue.end) for cue in cues] == [
                    ("第1章：让画面开始", pytest.approx(0.0), pytest.approx(1.1)),
                    ("金色方块与绿色长条，在深蓝色画布中相遇。", pytest.approx(1.1), pytest.approx(2.0)),
                ]
                assert all(0 <= cue.start < cue.end <= duration + 0.02 for cue in cues)
                print(f"Exported duration: {duration:.3f} seconds; full decode: successful")
                print(f"Rebased SRT cues: {[(cue.text, cue.start, cue.end) for cue in cues]!r}")
            finally:
                browser.close()

        assert not console_errors, f"Browser console errors: {console_errors}"
        assert not page_errors, f"Browser page errors: {page_errors}"
        assert not server_errors, f"HTTP 5xx responses: {server_errors}"
    finally:
        print(f"Browser console errors: {console_errors!r}")
        print(f"Browser page errors: {page_errors!r}")
        print(f"HTTP 5xx responses: {server_errors!r}")
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
