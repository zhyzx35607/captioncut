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
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]


def _green_center(path: Path, timestamp: float) -> tuple[int, int, float]:
    probe = json.loads(
        subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )["streams"][0]
    width, height = int(probe["width"]), int(probe["height"])
    pixels = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-ss", str(timestamp), "-i", str(path),
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        check=True,
        capture_output=True,
    ).stdout
    green_x = [
        index % width
        for index in range(width * height)
        if pixels[index * 3 + 1] > 150
        and pixels[index * 3] < 100
        and pixels[index * 3 + 2] < 100
    ]
    assert green_x, f"导出画面 {timestamp:.2f}s 未显示测试主体"
    return width, height, sum(green_x) / len(green_x)


def test_web_auto_follow_tracks_moving_subject_and_exports_playable_portrait(
    tmp_path: Path,
) -> None:
    source = tmp_path / "原创移动主体.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x202020:s=640x360:r=24:d=1.5",
            "-f", "lavfi", "-i", "color=c=lime:s=60x150:r=24:d=1.5",
            "-filter_complex",
            "[0:v][1:v]overlay=x=40+240*t:y=105:eval=frame[video]",
            "-map", "[video]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(source),
        ],
        check=True,
        capture_output=True,
    )

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
    )
    server_log = (tmp_path / "server.log").open("w+", encoding="utf-8")
    server = subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(tmp_path / "workspace"),
        ],
        cwd=ROOT,
        env=environment,
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                server_log.seek(0)
                pytest.fail(f"CaptionCut 网页服务启动失败：{server_log.read()}")
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    assert "text/html" in response.headers["Content-Type"]
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("CaptionCut 网页服务启动超时")
                time.sleep(0.1)

        output = tmp_path / "自动跟随竖屏成片.mp4"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(accept_downloads=True)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#videoFile").set_input_files(str(source))
            page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
            expect(page.locator("#cropMode")).to_be_enabled()
            with page.expect_response(
                lambda response: response.url.endswith("/api/reframe/analyze")
            ) as analysis_response:
                page.locator("#cropMode").select_option("auto")
            assert analysis_response.value.ok
            points = analysis_response.value.json()["points"]
            assert len(points) >= 2
            assert float(points[-1]["x"]) > float(points[0]["x"]) + 0.3
            expect(page.locator("#cropExport")).to_be_enabled()
            expect(page.locator("#cropHorizontal")).to_be_disabled()

            first_position = page.locator("#cropFrame").evaluate(
                "frame => parseFloat(frame.style.left)"
            )
            page.locator("#video").evaluate("video => video.play()")
            page.wait_for_function("() => document.querySelector('#video').currentTime > 1.1")
            last_position = page.locator("#cropFrame").evaluate(
                "frame => parseFloat(frame.style.left)"
            )
            assert last_position > first_position + 20
            page.locator("#video").evaluate("video => video.pause()")
            page.locator("#cropMode").select_option("crop")
            expect(page.locator("#cropHorizontal")).to_be_enabled()
            page.locator("#cropMode").select_option("auto")
            expect(page.locator("#cropExport")).to_be_enabled()

            with page.expect_response(
                lambda response: response.url.endswith("/api/reframe/export"), timeout=60000
            ) as export_response, page.expect_download(timeout=60000) as download:
                page.locator("#cropExport").click()
            assert export_response.value.ok
            download.value.save_as(output)
            result = export_response.value.json()
            player = browser.new_page()
            player.goto(base_url)
            player.evaluate(
                "url => { const video = document.createElement('video'); "
                "video.id = 'exportedVideo'; video.controls = true; video.muted = true; "
                "video.src = url; document.body.replaceChildren(video); }",
                result["url"],
            )
            player.wait_for_function(
                "() => document.querySelector('#exportedVideo').readyState >= 2"
            )
            player.locator("#exportedVideo").evaluate("video => video.play()")
            player.wait_for_function(
                "() => document.querySelector('#exportedVideo').currentTime > 0.3"
            )
            browser.close()

        metadata = json.loads(
            subprocess.run(
                [
                    "ffprobe", "-v", "error", "-show_streams", "-show_format",
                    "-of", "json", str(output),
                ],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
        stream = next(s for s in metadata["streams"] if s["codec_type"] == "video")
        assert stream["width"] * 16 == stream["height"] * 9
        assert float(metadata["format"]["duration"]) == pytest.approx(1.5, abs=0.2)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"],
            check=True,
            capture_output=True,
        )

        for timestamp in (0.3, 1.2):
            width, _, subject_center = _green_center(output, timestamp)
            assert abs(subject_center - width / 2) < width * 0.18
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
        server_log.close()
