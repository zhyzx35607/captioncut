import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def test_caption_search_jumps_between_real_subtitle_matches(tmp_path):
    from playwright.sync_api import sync_playwright

    root = Path(__file__).parents[1]
    video_path = root / "examples" / "subtitle_chapters" / "original.mp4"
    subtitle_path = root / "examples" / "chapters.srt"
    port_socket = socket.socket()
    port_socket.bind(("127.0.0.1", 0))
    port = port_socket.getsockname()[1]
    port_socket.close()
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"

    try:
        deadline = time.monotonic() + 15
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut server exited before becoming ready")
            try:
                urllib.request.urlopen(base, timeout=1).close()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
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
            page.goto(base, wait_until="domcontentloaded")
            page.locator("#videoFile").set_input_files(str(video_path))
            page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
            page.locator("#subtitleFile").set_input_files(str(subtitle_path))
            page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 5")

            page.evaluate("() => { document.querySelector('#video').currentTime = 1; }")
            page.wait_for_function(
                "() => Math.abs(document.querySelector('#video').currentTime - 1) < 0.5"
            )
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
            assert page.locator(".caption-search-result").count() == 3
            assert "3" in page.locator("#captionSearchStatus").inner_text()
            assert page.locator(".caption-search-result mark").count() == 3
            match_indices = page.locator(".caption-search-result").evaluate_all(
                "rows => rows.map(row => Number(row.dataset.index))"
            )
            assert match_indices == [0, 2, 3]
            assert page.locator("#segments .segment.is-search-match").count() == 3

            page.locator('.caption-search-result[data-index="0"]').click()
            assert_player_time(page, 0.0)
            assert "is-search-current" in page.locator("#segments .segment").nth(0).get_attribute("class")

            page.locator("#captionSearchNext").click()
            assert_player_time(page, 3.5)
            assert "is-search-current" in page.locator("#segments .segment").nth(2).get_attribute("class")

            page.locator("#captionSearchNext").click()
            assert_player_time(page, 4.0)
            assert "is-search-current" in page.locator("#segments .segment").nth(3).get_attribute("class")

            page.locator("#captionSearchPrevious").click()
            assert_player_time(page, 3.5)
            assert "is-search-current" in page.locator("#segments .segment").nth(2).get_attribute("class")
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def assert_player_time(page, expected):
    page.wait_for_function(
        f"() => Math.abs(document.querySelector('#video').currentTime - {expected}) < 0.5"
    )
    actual = page.locator("#video").evaluate("video => video.currentTime")
    assert abs(actual - expected) < 0.5
