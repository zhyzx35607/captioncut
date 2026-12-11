"""Real-browser smoke test for the silence-cut editor workflow."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from test_silence_cut_smoke import _duration


ROOT = Path(__file__).resolve().parents[1]


def test_browser_detects_selects_previews_and_exports_silence_cut() -> None:
    from playwright.sync_api import sync_playwright

    # Keep generated media and Chromium's transient profiles inside the workspace.
    task_tmp = ROOT / ".tmp"
    task_tmp.mkdir(exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="silence-ui-", dir=task_tmp))
    succeeded = False
    try:
        source = workdir / "spoken-with-silence.mp4"
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "examples" / "silence_trimmer" / "generate_sample.py"),
                "--output",
                str(source),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        source_duration = _duration(source)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, (str(ROOT / "src"), env.get("PYTHONPATH", "")))
        )
        env["TMPDIR"] = str(task_tmp)
        server_log_path = workdir / "captioncut-server.log"
        with server_log_path.open("w+") as server_log:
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
                    str(workdir / "server-workspace"),
                ],
                cwd=ROOT,
                env=env,
                stdout=server_log,
                stderr=subprocess.STDOUT,
            )
            base = f"http://127.0.0.1:{port}"
            try:
                deadline = time.monotonic() + 30
                while True:
                    if server.poll() is not None:
                        server_log.flush()
                        raise AssertionError(
                            f"CaptionCut 服务未能启动：{server_log_path.read_text()}"
                        )
                    try:
                        with urllib.request.urlopen(base, timeout=0.5) as response:
                            response.read(1)
                        break
                    except (OSError, urllib.error.URLError):
                        if time.monotonic() >= deadline:
                            server_log.flush()
                            raise AssertionError(
                                f"CaptionCut 服务启动超时：{server_log_path.read_text()}"
                            )
                        time.sleep(0.1)

                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    try:
                        page = browser.new_page(accept_downloads=True)
                        page.goto(base, wait_until="domcontentloaded")
                        page.locator("#videoFile").set_input_files(str(source))
                        page.wait_for_function(
                            "() => document.querySelector('#video').readyState >= 1 "
                            "&& document.querySelector('#silenceDetect').disabled === false",
                            timeout=30_000,
                        )
                        page.locator("#silenceNoiseDb").fill("-35")
                        page.locator("#silenceMinDuration").fill("1.2")
                        assert page.locator("#silenceNoiseDb").input_value() == "-35"
                        assert page.locator("#silenceMinDuration").input_value() == "1.2"
                        page.locator("#silenceDetect").click()
                        page.wait_for_function(
                            "document.querySelectorAll('#silenceList .silence-item').length >= 2",
                            timeout=60_000,
                        )
                        rows = page.locator("#silenceList .silence-item")
                        count = rows.count()
                        assert page.locator("#silenceTrack .silence-marker").count() == count
                        summary = page.locator("#silenceSummary").inner_text()
                        assert "将缩短约" in summary and "成片约" in summary
                        estimate = re.search(r"将缩短约 ([0-9.]+) 秒", summary)
                        assert estimate and float(estimate.group(1)) > 1

                        # Keep the second interval and leave the first one selected for removal.
                        first = rows.nth(0)
                        first_range = re.search(
                            r"([0-9.]+)–([0-9.]+) 秒", first.locator(".silence-item-meta").inner_text()
                        )
                        assert first_range
                        first_start, first_end = map(float, first_range.groups())
                        second = rows.nth(1)
                        second.locator("button").nth(1).click()
                        assert "已保留" in second.locator(".silence-item-meta").inner_text()
                        assert page.locator("#silenceTrack .silence-marker.is-kept").count() == 1
                        page.locator("#silenceCompactPreview").click()
                        page.wait_for_function(
                            "document.querySelector('#silenceStatus').textContent.includes('正在预览紧凑成片')"
                        )
                        page.locator("#video").evaluate(
                            "(video, time) => { video.pause(); video.currentTime = time; }",
                            first_start + 0.1,
                        )
                        page.wait_for_function(
                            "(end) => Math.abs(document.querySelector('#video').currentTime - end) < 0.15",
                            first_end,
                        )
                        assert abs(
                            page.locator("#video").evaluate("video => video.currentTime") - first_start
                        ) > 0.5, "紧凑预览没有跳过已标记剪除的静音段"

                        page.locator("#silenceExport").click()
                        page.wait_for_function(
                            "() => !document.querySelector('#silenceResult').hidden "
                            "&& document.querySelector('#silenceResultVideo').getAttribute('src')",
                            timeout=120_000,
                        )
                        result_url = page.locator("#silenceResultVideo").get_attribute("src")
                        assert result_url
                        result_name = page.locator("#silenceResultName").inner_text().split(" · ", 1)[0]
                    finally:
                        browser.close()

                with urllib.request.urlopen(base + result_url, timeout=60) as response:
                    output = workdir / result_name
                    output.write_bytes(response.read())
            finally:
                server.terminate()
                server.wait(timeout=10)

        output_duration = _duration(output)
        assert output_duration < source_duration - 1.5
        streams = json.loads(
            subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type",
                    "-of",
                    "json",
                    str(output),
                ],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )["streams"]
        assert {stream["codec_type"] for stream in streams} >= {"audio", "video"}
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
            check=True,
            capture_output=True,
        )
        succeeded = True
    finally:
        if succeeded:
            shutil.rmtree(workdir)
