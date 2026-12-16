"""Browser-level check for the two-point subtitle correction workflow."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from captioncut.subtitles import read_srt

ROOT = Path(__file__).resolve().parents[1]


def test_two_point_retiming_preview_apply_export_and_undo_in_editor(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    subprocess.run(
        [
            sys.executable,
            str(ROOT / "examples" / "two_point_retiming" / "generate_sample.py"),
            "--output-dir",
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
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
                raise AssertionError("CaptionCut 服务未能启动")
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
                page.locator("#videoFile").set_input_files(str(tmp_path / "原创夜航短片.mp4"))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#subtitleFile").set_input_files(str(tmp_path / "人为漂移字幕.srt"))
                page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 7")

                for selector, dialogue in (
                    ("#retimeCueA", "远处的金色信标开始闪烁。"),
                    ("#retimeCueB", "旅程在晨光抵达前继续。"),
                ):
                    option = page.locator(f"{selector} option").filter(has_text=dialogue).first
                    page.locator(selector).select_option(option.get_attribute("value"))
                page.locator("#retimeTargetA").fill("3")
                video_duration = page.locator("#video").evaluate("video => video.duration")
                assert video_duration > 15
                page.locator("#retimeTargetB").fill(str(video_duration - 0.5))
                assert "校正后的字幕超出视频时长" in page.locator("#retimeStatus").inner_text()
                assert not page.locator("#retimeComparison").is_hidden()
                assert page.locator("#retimeComparison tbody tr").count() == 7
                assert page.locator("#retimeApply").is_disabled()
                assert page.locator("#exportSrt").is_disabled()

                page.locator("#retimeTargetB").fill(str(video_duration + 1))
                assert page.locator("#retimeStatus").inner_text() == (
                    f"实际时间不能超过视频时长（{video_duration:.2f} 秒）。"
                )
                assert page.locator("#retimeComparison").is_hidden()
                assert page.locator("#retimeApply").is_disabled()

                page.locator("#retimeTargetB").fill("15")

                comparison = page.locator("#retimeComparison")
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& document.querySelectorAll('#retimeComparison tbody tr').length === 7"
                )
                comparison_text = comparison.inner_text()
                assert "航线尽头出现新的光点。" in comparison_text
                assert "7.00" in comparison_text and "9.00" in comparison_text
                assert page.locator("#retimeApply").is_enabled()
                assert page.locator("#exportSrt").is_disabled()
                assert page.locator("#exportVideo").is_disabled()

                # The editor's one video player renders the retimed cue at 9 seconds.
                video_url = page.locator("#video").get_attribute("src")
                page.locator("#video").evaluate("video => { video.currentTime = 9.1; }")
                page.wait_for_function(
                    "() => document.querySelector('#captionPreview').textContent "
                    "=== '航线尽头出现新的光点。'"
                )
                assert page.locator("#video").get_attribute("src") == video_url

                page.locator("#retimeApply").click()
                page.wait_for_function("() => !document.querySelector('#exportSrt').disabled")
                final_start = page.locator("#segments .segment").nth(6).locator("input[type='number']").first
                assert float(final_start.input_value()) == 19.8

                with page.expect_response(lambda response: response.url.endswith("/api/subtitles/export")) as exported:
                    page.locator("#exportSrt").click()
                result = exported.value.json()
                with urllib.request.urlopen(base + result["url"]) as response:
                    output = tmp_path / result["name"]
                    output.write_bytes(response.read())
                cues = read_srt(output)
                assert cues[1].start == 3
                assert cues[3].start == 9
                assert cues[5].start == 15
                assert cues[6].start == 19.8

                page.locator("#retimeUndo").click()
                page.wait_for_function(
                    "() => Number(document.querySelector('#segments .segment input[type=number]').value) === 0.5"
                )
                assert [
                    float(row.locator("input[type='number']").first.input_value())
                    for row in page.locator("#segments .segment").all()
                ] == [0.5, 2, 5, 7, 10, 12, 16]
                assert page.locator("#retimeUndo").is_hidden()
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
