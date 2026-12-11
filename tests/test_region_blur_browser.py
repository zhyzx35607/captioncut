"""真实浏览器的局部打码框选、预览与导出流程。"""

from __future__ import annotations

import hashlib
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
GENERATOR = ROOT / "examples" / "region_blur" / "generate_sample.py"


def _probe(path: Path) -> dict[str, object]:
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


def _gray_variance(path: Path, rectangle: tuple[int, int, int, int], timestamp: float | None = None) -> float:
    width, height, x, y = rectangle
    command = ["ffmpeg", "-v", "error"]
    if timestamp is not None:
        command.extend(["-ss", str(timestamp)])
    command.extend([
        "-i", str(path), "-vf", f"crop={width}:{height}:{x}:{y},format=gray",
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1",
    ])
    pixels = subprocess.run(command, check=True, capture_output=True).stdout
    mean = sum(pixels) / len(pixels)
    return sum((pixel - mean) ** 2 for pixel in pixels) / len(pixels)


def test_browser_selects_previews_and_exports_multiple_regions(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    source = tmp_path / "original.mp4"
    subprocess.run(
        [sys.executable, str(GENERATOR), "--output", str(source)],
        check=True,
        capture_output=True,
        text=True,
    )
    source_hash = hashlib.sha256(source.read_bytes()).digest()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), environment.get("PYTHONPATH", "")))
    )
    server = subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(tmp_path / "workspace"),
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                pytest.fail("CaptionCut 服务未能启动")
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    assert "region-blur.js" in response.read().decode()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("CaptionCut 服务启动超时")
                time.sleep(0.1)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                browser_errors: list[str] = []
                page.on("pageerror", lambda error: browser_errors.append(str(error)))
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.wait_for_function("() => document.querySelector('#projectSelect').value !== ''")
                page.locator("#regionBlurAdd").click()

                def draw_region(start: tuple[int, int], end: tuple[int, int]) -> None:
                    overlay = page.locator(".region-blur-overlay").bounding_box()
                    assert overlay is not None
                    page.mouse.move(overlay["x"] + overlay["width"] * start[0] / 640,
                                    overlay["y"] + overlay["height"] * start[1] / 360)
                    page.mouse.down()
                    page.mouse.move(overlay["x"] + overlay["width"] * end[0] / 640,
                                    overlay["y"] + overlay["height"] * end[1] / 360)
                    page.mouse.up()

                draw_region((32, 110), (302, 170))
                page.wait_for_function("() => document.querySelectorAll('.region-blur-card').length === 1")
                page.locator("#regionBlurAdd").click()
                draw_region((338, 110), (608, 170))
                page.wait_for_function("() => document.querySelectorAll('.region-blur-card').length === 2")

                overlay = page.locator(".region-blur-overlay").bounding_box()
                box = page.locator(".region-blur-box").nth(0).bounding_box()
                assert overlay is not None and box is not None
                before_move = page.locator(".region-blur-box").nth(0).evaluate(
                    "element => ({left: parseFloat(element.style.left), top: parseFloat(element.style.top)})"
                )
                page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                page.mouse.down()
                page.mouse.move(box["x"] + box["width"] / 2 + overlay["width"] * 4 / 640,
                                box["y"] + box["height"] / 2 + overlay["height"] * 3 / 360)
                page.mouse.up()
                moved = page.locator(".region-blur-box").nth(0).evaluate(
                    "element => ({left: parseFloat(element.style.left), top: parseFloat(element.style.top)})"
                )
                assert moved["left"] > before_move["left"]
                assert moved["top"] > before_move["top"]

                handle = page.locator(".region-blur-box").nth(0).locator(".handle-se").bounding_box()
                assert handle is not None
                before_resize = page.locator(".region-blur-box").nth(0).evaluate(
                    "element => ({width: parseFloat(element.style.width), height: parseFloat(element.style.height)})"
                )
                page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2)
                page.mouse.down()
                page.mouse.move(handle["x"] + handle["width"] / 2 + overlay["width"] * 5 / 640,
                                handle["y"] + handle["height"] / 2 + overlay["height"] * 5 / 360)
                page.mouse.up()
                resized = page.locator(".region-blur-box").nth(0).evaluate(
                    "element => ({width: parseFloat(element.style.width), height: parseFloat(element.style.height)})"
                )
                assert resized["width"] > before_resize["width"]
                assert resized["height"] > before_resize["height"]

                cards = page.locator(".region-blur-card")
                cards.nth(0).locator("input[data-field=end]").fill("3")
                cards.nth(0).locator("input[data-field=end]").press("Tab")
                cards.nth(1).locator("input[data-field=start]").fill("1")
                cards.nth(1).locator("input[data-field=start]").press("Tab")
                cards.nth(1).locator("input[data-field=end]").fill("2")
                cards.nth(1).locator("input[data-field=end]").press("Tab")

                preview_requests: list[dict[str, object]] = []
                export_requests: list[dict[str, object]] = []

                def record_request(request: object) -> None:
                    url = getattr(request, "url")
                    if "/api/region-blur/preview" in url:
                        preview_requests.append(json.loads(getattr(request, "post_data") or "{}"))
                    elif "/api/region-blur/export" in url:
                        export_requests.append(json.loads(getattr(request, "post_data") or "{}"))

                page.on("request", record_request)
                result = page.locator("#regionBlurResult")
                variances: dict[float, tuple[float, float]] = {}
                for timestamp in (0.5, 1.5, 2.5):
                    previous_src = result.evaluate("image => image.src")
                    page.locator("#regionBlurTime").fill(str(timestamp))
                    page.locator("#regionBlurPreview").click()
                    page.wait_for_function(
                        "previous => { const image = document.querySelector('#regionBlurResult'); "
                        "return image.src !== previous && image.complete && image.naturalWidth > 0; }",
                        arg=previous_src or "",
                    )
                    image_url = result.evaluate("image => image.src")
                    assert image_url.startswith(base_url)
                    preview_path = tmp_path / f"preview-{timestamp}.jpg"
                    with urllib.request.urlopen(image_url, timeout=30) as response:
                        preview_path.write_bytes(response.read())
                    variances[timestamp] = (
                        _gray_variance(preview_path, (260, 50, 40, 116)),
                        _gray_variance(preview_path, (260, 50, 343, 116)),
                    )

                assert len(preview_requests) == 3
                for request in preview_requests:
                    assert len(request["regions"]) == 2
                    assert request["regions"][0]["end"] == 3
                    assert request["regions"][1]["start"] == 1
                    assert request["regions"][1]["end"] == 2
                    assert request["regions"][0]["x"] > 32
                    assert request["regions"][0]["width"] > 270
                assert variances[0.5][0] < 1_000 and variances[0.5][1] > 2_000
                assert variances[1.5][0] < 1_000 and variances[1.5][1] < 1_000
                assert variances[2.5][0] < 1_000 and variances[2.5][1] > 2_000

                with page.expect_download() as download_info:
                    page.locator("#regionBlurExport").click()
                download = download_info.value
                output = tmp_path / "blurred.mp4"
                download.save_as(str(output))
                assert len(export_requests) == 1
                metadata = _probe(output)
                video_stream = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
                assert (video_stream["width"], video_stream["height"]) == (640, 360)
                assert float(metadata["format"]["duration"]) == pytest.approx(3, abs=0.15)
                assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
                assert _gray_variance(output, (260, 50, 40, 116), 1.5) < 1_000
                assert _gray_variance(output, (260, 50, 343, 116), 0.5) > 2_000
                assert _gray_variance(output, (260, 50, 343, 116), 1.5) < 1_000
                assert _gray_variance(output, (260, 50, 343, 116), 2.5) > 2_000
                assert hashlib.sha256(source.read_bytes()).digest() == source_hash
                assert browser_errors == []
            finally:
                browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
