from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
import urllib.request

import pytest


FIXTURE = Path(__file__).parent / "fixtures" / "sample.mp4"
ROOT = Path(__file__).resolve().parents[1]


def _python_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), env.get("PYTHONPATH", "")))
    )
    return env


def _probe(path: Path) -> dict[str, object]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,duration",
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


def _check_gif(path: Path, width: int, duration: float) -> None:
    metadata = _probe(path)
    stream = metadata["streams"][0]
    assert stream["width"] == width
    assert stream["height"] > 0
    actual_duration = float(metadata["format"]["duration"])
    assert abs(actual_duration - duration) < 0.3
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )


def test_cli_exports_real_gif_without_changing_source(tmp_path: Path) -> None:
    source_hash = hashlib.sha256(FIXTURE.read_bytes()).digest()
    help_result = subprocess.run(
        [sys.executable, "-m", "captioncut.gif_export", "--help"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=_python_env(),
    )
    assert "片段起始时间" in help_result.stdout

    output = tmp_path / "片段.gif"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut.gif_export",
            str(FIXTURE),
            "--output",
            str(output),
            "--start",
            "0.3",
            "--end",
            "1.1",
            "--width",
            "180",
            "--fps",
            "8",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=_python_env(),
    )

    assert output.is_file() and output.stat().st_size > 0
    _check_gif(output, width=180, duration=0.8)
    assert hashlib.sha256(FIXTURE.read_bytes()).digest() == source_hash


def test_local_web_exports_previews_and_downloads_real_gif(tmp_path: Path) -> None:
    playwright_api = pytest.importorskip(
        "playwright.sync_api", reason="浏览器冒烟测试需要安装 Playwright"
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    workspace = tmp_path / "workspace"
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
            str(workspace),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=_python_env(),
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    response.read(1)
                break
            except OSError:
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)

        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(accept_downloads=True)
            try:
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(FIXTURE))
                page.wait_for_function(
                    "() => !document.querySelector('#gifStartRange').disabled", timeout=15_000
                )
                page.locator("#gifWidth").fill("140")
                page.locator("#gifFps").fill("7")

                outputs = []
                for index, (start, end) in enumerate(((0.3, 1.1), (1.2, 2.0)), start=1):
                    for selector, value in (
                        ("#gifStartRange", start),
                        ("#gifEndRange", end),
                    ):
                        page.locator(selector).evaluate(
                            "(input, value) => { input.value = String(value); "
                            "input.dispatchEvent(new Event('input', { bubbles: true })); }",
                            value,
                        )
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/gif-export")
                        and response.request.method == "POST",
                        timeout=30_000,
                    ) as export_response:
                        page.locator("#gifExportButton").click()
                    result = export_response.value.json()
                    assert result["width"] == 140
                    assert abs(float(result["duration"]) - (end - start)) < 1e-9
                    outputs.append(result["output"])

                    preview = page.locator("#gifPreview")
                    preview.wait_for(state="visible")
                    page.wait_for_function(
                        "output => document.querySelector('#gifMeta').textContent.includes(output)",
                        arg=result["output"],
                    )
                    page.wait_for_function(
                        "() => { const image = document.querySelector('#gifPreview'); "
                        "return !image.hidden && image.complete && image.naturalWidth > 0; }"
                    )
                    assert f"时长 {end - start:.2f} 秒" in page.locator("#gifMeta").inner_text()
                    assert f"{result['size_bytes'] / 1024:.1f} KB" in page.locator("#gifMeta").inner_text()

                    with page.expect_download() as download_info:
                        page.locator("#gifDownload").click()
                    downloaded_path = tmp_path / f"downloaded-{index}.gif"
                    download_info.value.save_as(downloaded_path)
                    assert downloaded_path.stat().st_size == result["size_bytes"]
                    _check_gif(downloaded_path, width=140, duration=end - start)

                assert outputs[0] != outputs[1]
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=5)
