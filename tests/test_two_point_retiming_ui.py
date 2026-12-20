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
    source_srt = tmp_path / "人为漂移字幕.srt"
    original_source_srt = source_srt.read_bytes()
    source_cues = read_srt(source_srt)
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
                page.locator("#subtitleFile").set_input_files(str(source_srt))
                page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 7")

                for selector, dialogue in (
                    ("#retimeCueA", "远处的金色信标开始闪烁。"),
                    ("#retimeCueB", "旅程在晨光抵达前继续。"),
                ):
                    option = page.locator(f"{selector} option").filter(has_text=dialogue).first
                    page.locator(selector).select_option(option.get_attribute("value"))
                page.locator("#retimeTargetA").fill("3")
                page.locator("#retimeTargetB").fill("15")

                def editor_cues():
                    return [
                        (
                            float(row.locator("input[type='number']").nth(0).input_value()),
                            float(row.locator("input[type='number']").nth(1).input_value()),
                            row.locator("textarea").input_value(),
                        )
                        for row in page.locator("#segments .segment").all()
                    ]

                comparison = page.locator("#retimeComparison")
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& document.querySelectorAll('#retimeComparison tbody tr').length === 7"
                )
                comparison_text = comparison.inner_text()
                assert "航线尽头出现新的光点。" in comparison_text
                assert "7.00" in comparison_text and "9.00" in comparison_text
                summary = page.locator("#retimeSummary")
                assert not summary.is_hidden()
                summary_text = summary.inner_text()
                assert "锚点 A（#2）：原 2.000 秒 → 目标 3.000 秒；实际命中 3.000 秒。" in summary_text
                assert "锚点 B（#6）：原 12.000 秒 → 目标 15.000 秒；实际命中 15.000 秒。" in summary_text
                assert "全轨范围：0.500–17.000 秒 → 1.200–21.000 秒；整体时长：16.500 秒 → 19.800 秒。" in summary_text
                assert editor_cues() == [(cue.start, cue.end, cue.text) for cue in source_cues]
                assert page.locator("#retimeApply").is_enabled()
                assert page.locator("#retimeExport").is_enabled()
                assert page.locator("#exportSrt").is_disabled()
                assert page.locator("#exportVideo").is_disabled()

                with page.expect_download() as calibrated_download:
                    page.locator("#retimeExport").click()
                calibrated_srt = tmp_path / "预览校正字幕.srt"
                calibrated_download.value.save_as(calibrated_srt)
                calibrated_cues = read_srt(calibrated_srt)
                assert calibrated_cues[1].start == 3
                assert calibrated_cues[3].start == 9
                assert calibrated_cues[5].start == 15
                assert calibrated_cues[6].start == 19.8
                assert "原字幕尚未应用修改" in page.locator("#retimeStatus").inner_text()
                assert editor_cues() == [(cue.start, cue.end, cue.text) for cue in source_cues]
                assert source_srt.read_bytes() == original_source_srt

                page.locator("#retimeTargetB").fill("3")
                assert "时间递增" in page.locator("#retimeStatus").inner_text()
                assert page.locator("#retimeApply").is_disabled()
                assert page.locator("#retimeExport").is_disabled()
                assert page.locator("#retimeComparison").is_hidden()

                page.locator("#retimeTargetB").fill("15")
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& !document.querySelector('#retimeApply').disabled"
                )
                page.locator("#retimeTargetA").fill("0")
                page.wait_for_function(
                    "() => document.querySelector('#retimeStatus').textContent.includes('已拒绝整次校正')"
                )
                assert "开始时间不能小于 0" in page.locator("#retimeStatus").inner_text()
                assert page.locator("#retimeComparison").is_hidden()
                assert summary.is_hidden()
                assert page.locator("#retimeApply").is_disabled()
                assert page.locator("#retimeExport").is_disabled()
                assert editor_cues() == [(cue.start, cue.end, cue.text) for cue in source_cues]
                assert source_srt.read_bytes() == original_source_srt

                page.locator("#retimeTargetA").fill("3")
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& !document.querySelector('#retimeApply').disabled"
                )
                first_cue_end = page.locator("#segments .segment").first.locator(
                    "input[type='number']"
                ).nth(1)
                first_cue_end.fill("0.5001")
                page.locator("#retimeApply").click()
                page.wait_for_function(
                    "() => document.querySelector('#retimeStatus').textContent.includes('毫秒精度')"
                )
                assert page.locator("#retimeComparison").is_hidden()
                assert page.locator("#retimeApply").is_disabled()
                expected_after_invalid_collapse = [
                    (cue.start, 0.5001, cue.text) if index == 0 else (cue.start, cue.end, cue.text)
                    for index, cue in enumerate(source_cues)
                ]
                assert editor_cues() == expected_after_invalid_collapse

                first_cue_end.fill(str(source_cues[0].end))
                page.locator("#retimeTargetA").fill("3.01")
                page.locator("#retimeTargetA").fill("3")
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& !document.querySelector('#retimeApply').disabled"
                )
                assert editor_cues() == [(cue.start, cue.end, cue.text) for cue in source_cues]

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
