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

from captioncut.aspect_crop import export_crop

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "sample.mp4"
SAMPLE_GENERATOR = ROOT / "examples" / "aspect_crop" / "generate_sample.py"
SAMPLE_SUBTITLES = ROOT / "examples" / "aspect_crop" / "sample.srt"


def _probe(path: Path) -> dict[str, object]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _frame(path: Path, seconds: float = 0.4, crop: str | None = None) -> bytes:
    command = ["ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(path)]
    if crop is not None:
        command.extend(["-vf", f"crop={crop}"])
    command.extend(["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
    result = subprocess.run(
        command,
        check=True,
        capture_output=True,
    )
    return result.stdout


def _post_json(url: str, data: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def test_serve_uploads_previews_and_downloads_vertical_crop(tmp_path: Path) -> None:
    source = tmp_path / "original-wide.mp4"
    subprocess.run(
        [sys.executable, str(SAMPLE_GENERATOR), "--output", str(source)],
        check=True,
        capture_output=True,
        text=True,
    )
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()

    with socket.socket() as server_socket:
        server_socket.bind(("127.0.0.1", 0))
        port = server_socket.getsockname()[1]

    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (source_path, environment.get("PYTHONPATH", "")) if item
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
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                pytest.fail("captioncut serve 未能启动")
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    page = response.read().decode("utf-8")
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("captioncut serve 启动超时")
                time.sleep(0.1)

        assert "拖动取景框调整画面构图" in page
        with urllib.request.urlopen(f"{base_url}/aspect-crop.js", timeout=5) as response:
            assert "9:16" in response.read().decode("utf-8")

        boundary = "----CaptionCutCropSmokeBoundary"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="original-wide.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + source.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        upload_request = urllib.request.Request(
            f"{base_url}/api/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(upload_request, timeout=15) as response:
            uploaded = json.loads(response.read())

        video = uploaded["video"]
        stored_prefix, stored_name = video.split("_", 1)
        assert len(stored_prefix) == 8
        assert stored_name == source.name
        geometry = _post_json(
            f"{base_url}/api/crop/info",
            {
                "video": video,
                "aspect_ratio": "9:16",
                "horizontal": 100,
                "vertical": 50,
            },
        )
        assert geometry["x"] > 0
        assert geometry["x"] + geometry["crop_width"] >= geometry["source_width"] - 1

        exported = _post_json(
            f"{base_url}/api/crop/export",
            {
                "video": video,
                "aspect_ratio": "9:16",
                "horizontal": 100,
                "vertical": 50,
                "start": 0.2,
                "end": 1.7,
            },
        )
        with urllib.request.urlopen(f"{base_url}{exported['url']}", timeout=30) as response:
            downloaded = tmp_path / "vertical.mp4"
            downloaded.write_bytes(response.read())

        metadata = _probe(downloaded)
        video_stream = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
        assert (video_stream["width"], video_stream["height"]) == (
            geometry["output_width"],
            geometry["output_height"],
        )
        assert float(metadata["format"]["duration"]) == pytest.approx(1.5, abs=0.15)
        assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])

        decoded = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(downloaded), "-f", "null", "-"],
            check=False,
            capture_output=True,
            text=True,
        )
        assert decoded.returncode == 0, decoded.stderr
        assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash

        crop = ":".join(
            str(geometry[key]) for key in ("crop_width", "crop_height", "x", "y")
        )
        preview_frame = _frame(source, 0.8, crop)
        exported_frame = _frame(downloaded, 0.6)
        assert len(preview_frame) == len(exported_frame) == (
            geometry["output_width"] * geometry["output_height"] * 3
        )
        average_pixel_error = sum(
            abs(source - result) for source, result in zip(preview_frame, exported_frame)
        ) / len(preview_frame)
        assert average_pixel_error < 25
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def test_real_crop_preserves_audio_time_range_and_burns_subtitles(tmp_path: Path) -> None:
    captioned = tmp_path / "square.mp4"
    clean = tmp_path / "square-clean.mp4"
    subtitles = [{"start": 0.3, "end": 1.1, "text": "测试字幕"}]
    export_crop(
        FIXTURE,
        captioned,
        "1:1",
        subtitles=subtitles,
        start=0.3,
        end=1.5,
        font_size=24,
    )
    export_crop(
        FIXTURE,
        clean,
        "1:1",
        start=0.3,
        end=1.5,
        burn_subtitles=False,
    )

    metadata = _probe(captioned)
    video = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
    assert (video["width"], video["height"]) == (180, 180)
    assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
    assert float(metadata["format"]["duration"]) == pytest.approx(1.2, abs=0.15)

    rendered, plain = _frame(captioned), _frame(clean)
    assert len(rendered) == len(plain) == 180 * 180 * 3
    changed_pixels = sum(
        max(abs(red - clean_red), abs(green - clean_green), abs(blue - clean_blue)) > 25
        for red, green, blue, clean_red, clean_green, clean_blue in zip(
            rendered[0::3], rendered[1::3], rendered[2::3],
            plain[0::3], plain[1::3], plain[2::3],
        )
    )
    assert changed_pixels > 100


def test_browser_exports_and_plays_crop_and_blur(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    from captioncut.vertical_reframe import calculate_reframe

    source_video = tmp_path / "original-wide.mp4"
    sample_directory = ROOT / "examples" / "vertical_reframe"
    subprocess.run(
        [sys.executable, str(sample_directory / "generate_sample.py"), "--output", str(source_video)],
        check=True,
    )

    with socket.socket() as server_socket:
        server_socket.bind(("127.0.0.1", 0))
        port = server_socket.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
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
    # 用真实媒体播放与 Web Audio 采样检查声音，避免仅凭音轨存在判断可播放。
    playback_script = """async ({ selector, url }) => {
      const player = selector ? document.querySelector(selector) : document.createElement('video');
      if (url) {
        player.src = url;
        player.playsInline = true;
        document.body.append(player);
        await new Promise((resolve, reject) => {
          player.addEventListener('loadedmetadata', resolve, { once: true });
          player.addEventListener('error', () => reject(new Error('成片无法播放')), { once: true });
        });
      }
      const audio = new AudioContext();
      await audio.resume();
      const analyser = audio.createAnalyser();
      audio.createMediaElementSource(player).connect(analyser);
      analyser.connect(audio.destination);
      player.muted = false;
      player.currentTime = 0;
      await player.play();
      await new Promise(resolve => setTimeout(resolve, 450));
      const samples = new Float32Array(analyser.fftSize);
      analyser.getFloatTimeDomainData(samples);
      const result = {
        width: player.videoWidth, height: player.videoHeight, duration: player.duration,
        time: player.currentTime, paused: player.paused,
        rms: Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length)
      };
      player.pause();
      await audio.close();
      if (url) player.remove();
      return result;
    }"""
    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                pytest.fail("captioncut serve 未能启动")
            try:
                with urllib.request.urlopen(base_url, timeout=0.5):
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("captioncut serve 启动超时")
                time.sleep(0.1)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page(accept_downloads=True)
            try:
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source_video))
                page.wait_for_function(
                    "() => !document.querySelector('#cropRatio').disabled "
                    "&& document.querySelector('#cropResolution').textContent.includes('396 × 704')",
                    timeout=15_000,
                )
                original = page.evaluate(playback_script, {"selector": "#video"})
                assert (original["width"], original["height"]) == (1280, 720)
                assert original["time"] > 0.2 and not original["paused"] and original["rms"] > 0.01
                page.locator("#subtitleFile").set_input_files(str(sample_directory / "sample.srt"))
                page.wait_for_function(
                    "() => document.querySelectorAll('#segments .segment').length === 2",
                    timeout=15_000,
                )
                crop_frame = page.locator("#cropFrame")
                crop_frame.scroll_into_view_if_needed()
                frame, video_box = crop_frame.bounding_box(), page.locator("#video").bounding_box()
                assert frame is not None and video_box is not None
                drag_x, drag_y = frame["x"] + frame["width"] / 2, frame["y"] + frame["height"] / 2
                page.mouse.move(drag_x, drag_y)
                page.mouse.down()
                page.mouse.move(
                    drag_x + (video_box["width"] - frame["width"]) * 0.1, drag_y, steps=8,
                )
                page.mouse.up()
                horizontal = int(page.locator("#cropHorizontal").input_value())
                vertical = int(page.locator("#cropVertical").input_value())
                assert 58 <= horizontal <= 64
                geometry = calculate_reframe(1280, 720, "9:16", horizontal, vertical)
                frame = crop_frame.bounding_box()
                assert frame is not None
                assert frame["x"] - video_box["x"] == pytest.approx(
                    video_box["width"] * geometry.x / 1280, abs=2,
                )
                assert frame["width"] == pytest.approx(video_box["width"] * geometry.width / 1280, abs=2)
                page.locator("#video").evaluate("video => { video.currentTime = 0.8; }")
                caption = "拖动取景框，让黄色人物留在画面中"
                page.wait_for_function(
                    "caption => document.querySelector('#cropCaption').textContent.replaceAll('\\n', '').includes(caption)",
                    arg=caption,
                    timeout=5_000,
                )
                page.locator("#clipStart").fill("0.2")
                page.locator("#clipEnd").fill("1.7")
                video_name = page.evaluate("() => window.captionCutCropState.videoName")
                for mode in ("crop", "blur"):
                    page.locator("#cropMode").select_option(mode)
                    assert page.locator("#cropHorizontal").is_disabled() == (mode == "blur")
                    assert page.locator("#cropVertical").is_disabled() == (mode == "blur")
                    assert crop_frame.is_hidden() == (mode == "blur")
                    page.wait_for_function(
                        "() => { const video = document.querySelector('#cropVideo'); "
                        "return video.readyState >= 2 && !video.seeking && Math.abs(video.currentTime - 0.8) < 0.05; }",
                        timeout=15_000,
                    )
                    preview_path = tmp_path / f"preview-{mode}.png"
                    page.locator("#cropFinalViewport").screenshot(path=str(preview_path))
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/reframe/export")
                        and response.request.method == "POST",
                        timeout=60_000,
                    ) as export_response, page.expect_download(timeout=60_000) as download_info:
                        page.locator("#cropExport").click()
                    request_data = json.loads(export_response.value.request.post_data or "{}")
                    assert request_data["aspect_ratio"] == "9:16" and request_data["mode"] == mode
                    assert request_data["horizontal"] == horizontal
                    assert any(segment["text"] == caption for segment in request_data["segments"])
                    assert (request_data["start"], request_data["end"]) == ("0.2", "1.7")
                    result = export_response.value.json()
                    downloaded = tmp_path / f"browser-{mode}.mp4"
                    download_info.value.save_as(downloaded)
                    metadata = _probe(downloaded)
                    video_stream = next(
                        stream for stream in metadata["streams"] if stream["codec_type"] == "video"
                    )
                    width, height = video_stream["width"], video_stream["height"]
                    assert (width, height) == (geometry.width, geometry.height)
                    assert float(metadata["format"]["duration"]) == pytest.approx(1.5, abs=0.15)
                    assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
                    exported_frame = _frame(downloaded, 0.6)
                    preview_pixels = subprocess.run(
                        [
                            "ffmpeg", "-v", "error", "-i", str(preview_path),
                            "-vf", f"scale={width}:{height}", "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
                        ],
                        check=True, capture_output=True,
                    ).stdout
                    # 裁切比较上方 75%；模糊背景比较完整前景，避开底部字幕与不同模糊核。
                    first_row, last_row = (0, int(height * 0.75)) if mode == "crop" else (
                        int(height * 0.4), int(height * 0.6)
                    )
                    region = slice(first_row * width * 3, last_row * width * 3)
                    assert len(preview_pixels) == len(exported_frame) == width * height * 3
                    assert sum(
                        abs(left - right) for left, right in zip(preview_pixels[region], exported_frame[region])
                    ) / len(exported_frame[region]) < 20
                    if mode == "crop":
                        source_crop = _frame(
                            source_video, 0.8, f"{geometry.width}:{geometry.height}:{geometry.x}:{geometry.y}"
                        )
                        assert sum(
                            abs(left - right) for left, right in zip(source_crop[region], exported_frame[region])
                        ) / len(exported_frame[region]) < 25
                    else:
                        middle_row = height // 2 * width * 3
                        left = exported_frame[middle_row + 9:middle_row + 12]
                        right = exported_frame[middle_row + (width - 4) * 3:middle_row + (width - 3) * 3]
                        assert left[0] > left[1] * 1.5  # 完整前景保留红色左边缘。
                        assert right[1] > right[0] * 1.5  # 完整前景保留青色右边缘。
                    lower = exported_frame[int(height * 0.75) * width * 3:]
                    assert sum(
                        all(channel > 205 for channel in lower[index:index + 3])
                        for index in range(0, len(lower), 3)
                    ) > 30
                    playback = page.evaluate(playback_script, {"url": f"{base_url}{result['url']}"})
                    assert (playback["width"], playback["height"]) == (width, height)
                    assert playback["duration"] == pytest.approx(1.5, abs=0.15)
                    assert playback["time"] > 0.2 and not playback["paused"] and playback["rms"] > 0.01

                for ratio, dimensions in (("1:1", "720 × 720"), ("original", "1280 × 720")):
                    page.locator("#cropRatio").select_option(ratio)
                    page.wait_for_function(
                        "size => document.querySelector('#cropResolution').textContent.includes(size)",
                        arg=dimensions,
                    )
                with page.expect_response(
                    lambda response: response.url.endswith("/api/project")
                    and response.request.method == "POST"
                    and json.loads(response.request.post_data or "{}").get("reframe", {}).get("aspect_ratio") == "1:1"
                ):
                    page.locator("#cropRatio").select_option("1:1")
                page.reload(wait_until="domcontentloaded")
                page.wait_for_function(
                    "name => Array.from(document.querySelector('#projectSelect').options).some(option => option.value === name)",
                    arg=video_name,
                )
                page.locator("#projectSelect").select_option(video_name)
                page.locator("#loadProject").click()
                page.wait_for_function(
                    "() => document.querySelector('#cropResolution').textContent.includes('720 × 720')",
                )
                assert page.locator("#cropRatio").input_value() == "1:1"
                assert page.locator("#cropMode").input_value() == "blur"
                assert int(page.locator("#cropHorizontal").input_value()) == horizontal
                assert page.locator("#cropHorizontal").is_disabled()
                assert page.locator("#cropVertical").is_disabled()
            finally:
                browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
