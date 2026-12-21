"""真实网页端字幕精华合集流程烟测。"""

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
from captioncut.video.render import ffprobe_duration, render_video

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "tests" / "fixtures" / "sample.mp4"


def _rgb_frame(video: Path, frame_number: int) -> tuple[int, int, bytes]:
    dimensions = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0:s=,",
            str(video),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    width, height = (int(value) for value in dimensions.stdout.strip().split(","))
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-vf",
            f"select=eq(n\\,{frame_number})",
            "-vsync",
            "0",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    expected_bytes = width * height * 3
    if len(result.stdout) != expected_bytes:
        raise AssertionError(
            f"第 {frame_number} 帧大小异常：{len(result.stdout)} != {expected_bytes}"
        )
    return width, height, result.stdout


def _subtitle_region_difference(
    without_subtitles: Path, burned_video: Path, frame_number: int
) -> tuple[int, int]:
    width, height, baseline = _rgb_frame(without_subtitles, frame_number)
    burned_width, burned_height, burned = _rgb_frame(burned_video, frame_number)
    if (burned_width, burned_height) != (width, height):
        raise AssertionError("无字幕基线与烧录视频的画面尺寸不一致")

    changed_pixels = 0
    total_difference = 0
    region_top = round(height * 2 / 3)
    for y in range(region_top, height):
        for x in range(width):
            offset = (y * width + x) * 3
            difference = sum(
                abs(baseline[offset + channel] - burned[offset + channel])
                for channel in range(3)
            )
            total_difference += difference
            changed_pixels += difference > 100
    return changed_pixels, total_difference


def test_browser_exports_selected_highlights_and_keeps_subtitle_burn_in(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    subtitles = tmp_path / "精华字幕.srt"
    subtitles.write_text(
        "1\n00:00:00,500 --> 00:00:01,000\n第一句保留\n\n"
        "2\n00:00:01,400 --> 00:00:01,800\n第二句保留\n\n"
        "3\n00:00:02,400 --> 00:00:02,700\n未选中的句子\n",
        encoding="utf-8",
    )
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
                page = browser.new_page(
                    accept_downloads=True, viewport={"width": 1440, "height": 1100}
                )
                page.set_default_timeout(15000)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(VIDEO))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.wait_for_function(
                    "() => document.querySelector('#status').textContent.includes('已导入 sample.mp4')"
                )
                page.locator("#subtitleFile").set_input_files(str(subtitles))
                expect(page.locator("#segments .segment")).to_have_count(3)

                # Choose in reverse order; the preview list must follow source time.
                choices = page.locator(".montage-select input")
                choices.nth(1).check()
                choices.nth(0).check()
                page.locator("#montagePreRoll").fill("0.3")
                page.locator("#montagePostRoll").fill("0.3")
                selected = page.locator("#montageSelected li")
                expect(selected).to_have_count(2)
                assert selected.nth(0).inner_text().startswith("#1 · 0.50–1.00 秒 · 第一句保留")
                assert selected.nth(1).inner_text().startswith("#2 · 1.40–1.80 秒 · 第二句保留")
                expect(page.locator("#montageSummary")).to_have_text(
                    "已选 2 条字幕，按原视频顺序排列；合并后共 1 段，预计总时长 1.90 秒。"
                )
                selected.nth(0).get_by_role("button", name="试听第 1 条精华片段").click()
                page.wait_for_function(
                    "() => Math.abs(document.querySelector('#video').currentTime - 0.2) < 0.08"
                )

                with page.expect_response(
                    lambda response: response.url.endswith("/api/transcript-montage/export")
                    and response.request.method == "POST",
                    timeout=60000,
                ) as montage_response:
                    page.locator("#montageExport").click()
                response = montage_response.value
                assert response.status == 200
                payload = response.request.post_data_json
                assert payload["selected_indices"] == [1, 0]
                assert payload["pre_roll"] == payload["post_roll"] == 0.3
                expect(page.locator("#montageSummary")).to_contain_text("导出完成：1 段")
                results = page.locator("#montageResults")
                video_link = results.get_by_role("link", name="下载精华视频")
                subtitle_link = results.get_by_role("link", name="下载对应 SRT")
                with page.expect_download(timeout=60000) as download_info:
                    video_link.click()
                montage_video = tmp_path / download_info.value.suggested_filename
                download_info.value.save_as(montage_video)
                with page.expect_download() as download_info:
                    subtitle_link.click()
                montage_subtitle = tmp_path / download_info.value.suggested_filename
                download_info.value.save_as(montage_subtitle)

                assert ffprobe_duration(montage_video) == pytest.approx(1.9, abs=0.12)
                cues = read_srt(montage_subtitle)
                assert [cue.text for cue in cues] == ["第一句保留", "第二句保留"]
                assert [cue.start for cue in cues] == pytest.approx([0.3, 1.2])
                assert [cue.end for cue in cues] == pytest.approx([0.8, 1.6])

                # The existing full-video subtitle burn-in action remains usable.
                page.locator("#styleColor").evaluate(
                    "input => { input.value = '#00ff00'; input.dispatchEvent(new Event('input', {bubbles: true})); }"
                )
                with page.expect_download(timeout=60000) as burn_in_download:
                    page.locator("#exportVideo").click()
                burn_in_video = tmp_path / burn_in_download.value.suggested_filename
                burn_in_download.value.save_as(burn_in_video)
                expect(page.locator("#status")).to_contain_text("带字幕视频已导出")
                assert ffprobe_duration(burn_in_video) == pytest.approx(3.0, abs=0.12)

                no_cue_video = tmp_path / "without-subtitles.mp4"
                render_video(
                    VIDEO,
                    [],
                    no_cue_video,
                    style=page.evaluate("() => window.captionCutCropState.style"),
                )
                quiet_changed, quiet_difference = _subtitle_region_difference(
                    no_cue_video, burn_in_video, 30
                )
                cue_changed, cue_difference = _subtitle_region_difference(
                    no_cue_video, burn_in_video, 18
                )
                assert quiet_changed < 100
                assert cue_changed > quiet_changed + 500
                assert cue_difference > quiet_difference * 4
            finally:
                browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
