import hashlib
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright


def test_web_subtitle_quality_report_locates_rows_without_editing_source(tmp_path):
    root = Path(__file__).parents[1]
    source_video = Path(__file__).parent / "fixtures" / "sample.mp4"
    source_subtitle = tmp_path / "质量检查.srt"
    original_subtitle = (
        "1\n00:00:00,000 --> 00:00:00,500\n开场\n\n"
        "2\n00:00:02,000 --> 00:00:02,200\n这条字幕速度超快内容文本\n\n"
        "3\n00:00:02,100 --> 00:00:02,900\n重叠字幕\n\n"
        "4\n00:00:01,900 --> 00:00:02,000\n倒退\n"
    ).encode("utf-8")
    source_subtitle.write_bytes(original_subtitle)
    source_digest = hashlib.sha256(original_subtitle).hexdigest()

    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]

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
    base_url = f"http://127.0.0.1:{port}"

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

        console_errors = []
        page_errors = []
        server_errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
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

            try:
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source_video))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.wait_for_function("() => document.querySelector('#projectSelect').value !== ''")

                page.locator("#subtitleFile").set_input_files(str(source_subtitle))
                page.wait_for_function(
                    "() => document.querySelectorAll('#primaryQualityReport .quality-issue').length === 3"
                )
                assert page.locator(
                    "#primaryQualityReport .quality-issue strong"
                ).all_text_contents() == [
                    "字幕时间顺序倒退 · 第 4 条 · 1.90–2.00 秒",
                    "阅读速度 · 第 2 条 · 2.00–2.20 秒",
                    "字幕重叠 · 第 3 条 · 2.10–2.90 秒",
                ]
                assert [
                    text.split("；", maxsplit=1)[0]
                    for text in page.locator(
                        "#primaryQualityReport .quality-issue span"
                    ).all_text_contents()
                ] == [
                    "问题区间：1.90–2.00 秒",
                    "问题区间：2.00–2.20 秒",
                    "问题区间：2.10–2.20 秒",
                ]

                page.locator("#primaryQualityReport .quality-issue").nth(0).click()
                page.wait_for_function(
                    "() => document.querySelector('.segment[data-index=\"2\"]').classList.contains('is-quality-highlight') "
                    "&& document.querySelector('.segment[data-index=\"3\"]').classList.contains('is-quality-highlight') "
                    "&& Math.abs(document.querySelector('#video').currentTime - 1.9) < 0.05"
                )
                page.locator("#primaryQualityReport .quality-issue").nth(2).click()
                page.wait_for_function(
                    "() => document.querySelector('.segment[data-index=\"1\"]').classList.contains('is-quality-highlight') "
                    "&& document.querySelector('.segment[data-index=\"2\"]').classList.contains('is-quality-highlight') "
                    "&& Math.abs(document.querySelector('#video').currentTime - 2.1) < 0.05"
                )
                assert page.locator("#segments .segment textarea").evaluate_all(
                    "inputs => inputs.map(input => input.value)"
                ) == ["开场", "这条字幕速度超快内容文本", "重叠字幕", "倒退"]
            finally:
                browser.close()

        assert not console_errors, f"Browser console errors: {console_errors}"
        assert not page_errors, f"Browser page errors: {page_errors}"
        assert not server_errors, f"HTTP 5xx responses: {server_errors}"
        assert source_subtitle.read_bytes() == original_subtitle
        assert hashlib.sha256(source_subtitle.read_bytes()).hexdigest() == source_digest
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
