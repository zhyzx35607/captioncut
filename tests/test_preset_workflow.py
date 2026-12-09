from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "tests" / "fixtures" / "sample.mp4"


def _start_server(port: int, workspace: Path) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
    )
    return subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(workspace),
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _wait_for_server(server: subprocess.Popen, base_url: str) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if server.poll() is not None:
            pytest.fail("CaptionCut server exited before becoming ready")
        try:
            with urllib.request.urlopen(base_url, timeout=0.5):
                return
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    pytest.fail("CaptionCut server did not become ready")


def _stop_server(server: subprocess.Popen) -> None:
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def _json_get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.load(response)


def _probe(path: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,width,height:format=duration", "-of", "json", str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def test_browser_saves_preset_reopens_project_and_exports_styled_video(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    workspace = tmp_path / "workspace"
    server = _start_server(port, workspace)
    try:
        _wait_for_server(server, base_url)
        subtitles = tmp_path / "roundtrip.srt"
        subtitles.write_text(
            "1\n00:00:00,300 --> 00:00:02,600\n预设重新打开并导出\n", encoding="utf-8"
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(accept_downloads=True)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#videoFile").set_input_files(str(VIDEO))
            page.wait_for_function("() => window.captionCutCropState?.videoName")
            page.locator("#subtitleFile").set_input_files(str(subtitles))
            page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 1")
            page.locator("#projectName").fill("预设重开导出验证")

            preset_name = "Round 2 黄金字幕"
            page.locator("#styleFontFamily").fill("WenQuanYi Zen Hei")
            page.locator("#styleFontSize").fill("34")
            page.locator("#styleOutlineWidth").fill("3")
            page.locator("#styleColor").evaluate(
                "element => { element.value = '#FFE600'; element.dispatchEvent(new Event('input', {bubbles:true})); }"
            )
            page.wait_for_function(
                "() => window.captionCutCropState.subtitleStyle().font_size === 34 "
                "&& window.captionCutCropState.subtitleStyle().color === '#FFE600'"
            )
            page.once("dialog", lambda dialog: dialog.accept(preset_name))
            page.locator("#savePreset").click()
            page.locator("#presetSelect option").filter(has_text=preset_name).wait_for(state="attached")

            video_key = page.evaluate("() => window.captionCutCropState.videoName")
            project_url = f"{base_url}/api/project?video={video_key}"
            expected_style = {
                "font_family": "WenQuanYi Zen Hei",
                "font_size": 34,
                "color": "#FFE600",
                "outline_color": "#101010",
                "outline_width": 3,
                "background_color": "#000000",
                "background_opacity": 0,
                "position_x": 50,
                "position_y": 92,
            }
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                project = _json_get(project_url)
                if project["name"] == "预设重开导出验证" and project["style"] == expected_style:
                    break
                time.sleep(0.1)
            assert project["name"] == "预设重开导出验证"
            assert project["style"] == expected_style
            assert project["segments"] == [
                {"start": 0.3, "end": 2.6, "text": "预设重新打开并导出"}
            ]
            presets = _json_get(f"{base_url}/api/style-presets")["presets"]
            assert any(item["name"] == preset_name and item["style"] == expected_style for item in presets)

            _stop_server(server)
            server = _start_server(port, workspace)
            _wait_for_server(server, base_url)
            page.goto(base_url, wait_until="domcontentloaded")
            page.wait_for_function(
                "() => [...document.querySelector('#projectSelect').options]"
                ".some(option => option.textContent === '预设重开导出验证')"
            )
            page.locator("#projectSelect").select_option(video_key)
            page.locator("#loadProject").click()
            page.wait_for_function(
                "() => document.querySelector('#status').textContent.includes('已打开项目')"
            )
            assert page.locator("#segments .segment textarea").input_value() == "预设重新打开并导出"

            page.locator("#styleFontSize").fill("24")
            page.wait_for_function("() => window.captionCutCropState.subtitleStyle().font_size === 24")
            page.locator("#presetSelect").select_option(label=preset_name)
            page.locator("#applyPreset").click()
            page.wait_for_function(
                "() => window.captionCutCropState.subtitleStyle().font_size === 34 "
                "&& window.captionCutCropState.subtitleStyle().color === '#FFE600'"
            )

            with page.expect_response(
                lambda response: response.url.endswith("/api/video/export")
                and response.request.method == "POST",
                timeout=60_000,
            ) as export_response:
                with page.expect_download(timeout=60_000) as download_info:
                    page.locator("#exportVideo").click()
            assert export_response.value.status == 200
            export_payload = json.loads(export_response.value.request.post_data or "{}")
            assert export_payload["style"] == expected_style
            assert export_payload["segments"] == project["segments"]
            downloaded = tmp_path / "preset-roundtrip-captioned.mp4"
            download_info.value.save_as(downloaded)

            metadata = _probe(downloaded)
            video_stream = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
            assert (video_stream["width"], video_stream["height"]) == (320, 180)
            assert float(metadata["format"]["duration"]) == pytest.approx(3, abs=0.15)
            assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])

            frame = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", "1", "-i",
                    str(downloaded), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
                ],
                check=True,
                capture_output=True,
            ).stdout
            yellow_caption_pixels = sum(
                red > 180 and green > 160 and blue < 100
                for red, green, blue in zip(frame[0::3], frame[1::3], frame[2::3])
            )
            assert yellow_caption_pixels > 30
            assert "带字幕视频已导出" in page.locator("#status").text_content()
            print(
                "Real-app verification passed: saved/reopened/applied preset; "
                f"exported {video_stream['width']}x{video_stream['height']} MP4, "
                f"{float(metadata['format']['duration']):.2f}s, audio present, "
                f"{yellow_caption_pixels} yellow caption pixels in decoded frame."
            )
    finally:
        if server.poll() is None:
            _stop_server(server)
