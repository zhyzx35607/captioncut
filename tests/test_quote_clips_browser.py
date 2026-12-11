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


def test_browser_searches_previews_and_exports_two_quote_clips(tmp_path: Path) -> None:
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
                page.locator("#subtitleFile").set_input_files(str(SUBTITLES))
                page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 5")

                page.locator("#captionSearchInput").fill("章")
                try:
                    page.wait_for_function(
                        "() => document.querySelector('#captionSearchStatus').textContent.includes('命中 3 条')",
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
                assert results.count() == 3
                assert results.nth(0).get_attribute("data-index") == "0"
                assert results.nth(1).get_attribute("data-index") == "2"
                assert results.nth(2).get_attribute("data-index") == "3"
                results.nth(0).click()
                page.wait_for_function("() => document.querySelector('#video').currentTime < 0.5")
                results.nth(1).click()
                page.wait_for_function(
                    "() => Math.abs(document.querySelector('#video').currentTime - 3.5) < 0.5"
                )

                checkboxes = page.locator("#captionSearchResults .quote-clip-select")
                checkboxes.nth(0).check()
                checkboxes.nth(1).check()
                page.locator("#quoteClipCreate").click()
                clips = page.locator("#quoteClipList .quote-clip-item")
                assert clips.count() == 2
                clips.nth(0).locator("input").nth(0).fill("0.2")
                clips.nth(0).locator("input").nth(1).fill("1.3")
                clips.nth(1).locator("input").nth(0).fill("3.8")
                clips.nth(1).locator("input").nth(1).fill("5.7")

                for index, start, end in ((0, 0.2, 1.3), (1, 3.8, 5.7)):
                    clips.nth(index).get_by_role("button", name="试听此段").click()
                    page.wait_for_function(
                        f"() => Math.abs(document.querySelector('#video').currentTime - {start}) < 0.15"
                    )
                    page.wait_for_function(
                        f"() => !document.querySelector('#video').paused && document.querySelector('#video').currentTime > {start}"
                    )
                    page.wait_for_function("() => document.querySelector('#video').paused")
                    assert page.locator("#video").evaluate("video => video.currentTime") == pytest.approx(
                        end, abs=0.12
                    )

                page.locator("#quoteClipExport").click()
                page.wait_for_function(
                    "() => document.querySelector('#quoteClipStatus').textContent.includes('已导出 2 个 MP4')",
                    timeout=60000,
                )
                exported_rows = page.locator(".quote-clip-export-item")
                assert exported_rows.count() == 2

                for index, expected_duration in enumerate((1.1, 1.9)):
                    row = exported_rows.nth(index)
                    video_url = row.locator("a").nth(0).get_attribute("href")
                    subtitle_url = row.locator("a").nth(1).get_attribute("href")
                    assert video_url and subtitle_url
                    with urllib.request.urlopen(base_url + video_url) as response:
                        exported_video = tmp_path / f"片段{index + 1}.mp4"
                        exported_video.write_bytes(response.read())
                    with urllib.request.urlopen(base_url + subtitle_url) as response:
                        exported_subtitle = tmp_path / f"片段{index + 1}.srt"
                        exported_subtitle.write_bytes(response.read())

                    duration = ffprobe_duration(exported_video)
                    assert duration == pytest.approx(expected_duration, abs=0.12)
                    cues = read_srt(exported_subtitle)
                    assert cues
                    assert min(cue.start for cue in cues) == 0
                    assert max(cue.end for cue in cues) <= duration + 0.02
                    if index == 0:
                        assert cues[0].text == "第1章：让画面开始"
                        assert cues[0].end == pytest.approx(1.1)
                    else:
                        assert cues[0].text == "一个想法，从这里延续到下一章。"
                        assert cues[0].end == pytest.approx(0.7)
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
