"""在真实浏览器中搜索、试听并导出字幕金句片段。"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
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


def test_browser_exports_contiguous_quote_cues_with_clip_relative_srt(tmp_path: Path) -> None:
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

    try:
        deadline = time.monotonic() + 15
        while True:
            if server.poll() is not None:
                pytest.fail("CaptionCut 服务未能启动")
            try:
                with urllib.request.urlopen(base_url, timeout=1):
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("CaptionCut 服务启动超时")
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                page.set_default_timeout(15000)
                browser_errors = []
                search_requests = []
                search_responses = []
                page.on("pageerror", lambda error: browser_errors.append(str(error)))
                page.on("console", lambda message: browser_errors.append(message.text) if message.type == "error" else None)
                page.on(
                    "request",
                    lambda request: search_requests.append(request.post_data)
                    if request.url.endswith("/api/captions/search") else None,
                )
                page.on(
                    "response",
                    lambda response: search_responses.append(response.status)
                    if response.url.endswith("/api/captions/search") else None,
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
                try:
                    page.wait_for_function(
                        "() => document.querySelector('#captionSearchStatus').textContent.includes('命中 2 条')",
                        timeout=10000,
                    )
                except Exception as error:
                    raise AssertionError(
                        "字幕搜索未完成："
                        f"状态={page.locator('#captionSearchStatus').inner_text()!r}，"
                        f"请求={search_requests!r}，响应状态={search_responses!r}，"
                        f"结果={page.locator('#captionSearchResults').inner_text()!r}，"
                        f"浏览器错误={browser_errors!r}"
                    ) from error
                results = page.locator(".caption-search-result")
                assert results.count() == 2
                assert results.nth(0).get_attribute("data-index") == "0"
                assert results.nth(1).get_attribute("data-index") == "1"
                results.nth(0).click()
                page.wait_for_function("() => document.querySelector('#video').currentTime < 0.5")
                results.nth(1).click()
                page.wait_for_function(
                    "() => Math.abs(document.querySelector('#video').currentTime - 1.5) < 0.5"
                )

                checkboxes = page.locator("#captionSearchResults .quote-clip-select")
                checkboxes.nth(0).check()
                checkboxes.nth(1).check()
                page.locator("#quoteClipCreate").click()
                clips = page.locator("#quoteClipList .quote-clip-item")
                assert clips.count() == 1, "两条连续字幕应组成同一个片段"
                assert "第1章：让画面开始" in clips.nth(0).locator("strong").inner_text()
                clips.nth(0).locator("input").nth(0).fill("0.4")
                clips.nth(0).locator("input").nth(1).fill("2.4")

                clips.nth(0).get_by_role("button", name="试听此段").click()
                page.wait_for_timeout(1000)
                print(page.locator("#video").evaluate("video => ({currentTime: video.currentTime, paused: video.paused, seeking: video.seeking, readyState: video.readyState, networkState: video.networkState, duration: video.duration, src: video.currentSrc})"))
                page.wait_for_function(
                    "() => Math.abs(document.querySelector('#video').currentTime - 0.4) < 0.15"
                )
                page.wait_for_function(
                    "() => !document.querySelector('#video').paused && document.querySelector('#video').currentTime > 0.4"
                )
                page.wait_for_function("() => document.querySelector('#video').paused")
                assert page.locator("#video").evaluate("video => video.currentTime") == pytest.approx(
                    2.4, abs=0.12
                )

                page.locator("#quoteClipExport").click()
                page.wait_for_function(
                    "() => document.querySelector('#quoteClipStatus').textContent.includes('已导出 1 个 MP4')",
                    timeout=60000,
                )
                exported_rows = page.locator(".quote-clip-export-item")
                assert exported_rows.count() == 1
                row = exported_rows.nth(0)
                video_link = row.get_by_role("link", name="下载 MP4")
                subtitle_link = row.get_by_role("link", name="下载 SRT")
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

                duration = ffprobe_duration(exported_video)
                assert duration == pytest.approx(2.0, abs=0.12)
                cues = read_srt(exported_subtitle)
                assert [(cue.text, cue.start, cue.end) for cue in cues] == [
                    ("第1章：让画面开始", pytest.approx(0), pytest.approx(1.1)),
                    ("金色方块与绿色长条，在深蓝色画布中相遇。", pytest.approx(1.1), pytest.approx(2.0)),
                ]
                assert max(cue.end for cue in cues) <= duration + 0.02
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-xerror", "-i", str(exported_video), "-f", "null", "-"],
                    check=True,
                    capture_output=True,
                )
            finally:
                browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
