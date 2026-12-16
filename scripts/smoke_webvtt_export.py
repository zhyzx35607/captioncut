#!/usr/bin/env python3
"""用真实浏览器验证 WebVTT 导入、预览、导出及错误诊断。"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from captioncut.subtitles import SubtitleCue, parse_vtt  # noqa: E402

PRIMARY_VTT = (
    "WEBVTT\n\n"
    "中文主字幕\n"
    "00:00.250 --> 00:01.250\n"
    "你好，世界！\n第二行字幕。\n\n"
    "second\n"
    "00:01.500 --> 00:02.500\n"
    "继续测试。\n"
)
SECONDARY_VTT = (
    "WEBVTT\n\n"
    "English subtitle\n"
    "00:00.250 --> 00:01.250\n"
    "Hello, world!\nSecond line.\n\n"
    "second-en\n"
    "00:01.500 --> 00:02.500\n"
    "Keep testing.\n"
)
EXPECTED_BILINGUAL_CUES = [
    SubtitleCue(0.25, 1.25, "你好，世界！\n第二行字幕。\nHello, world!\nSecond line."),
    SubtitleCue(1.5, 2.5, "继续测试。\nKeep testing."),
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment(temporary: Path) -> dict[str, str]:
    home = temporary / "home"
    home.mkdir()
    environment = os.environ.copy()
    environment.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "PYTHONUTF8": "1",
            "TMPDIR": str(temporary),
        }
    )
    source_path = str(PROJECT_ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (source_path, environment.get("PYTHONPATH")) if path
    )
    return environment


def run(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def make_test_video(path: Path, environment: dict[str, str]) -> None:
    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x263746:s=320x180:r=24:d=3",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            "-movflags",
            "+faststart",
            str(path),
        ],
        environment,
    )


def start_server(work_dir: Path, environment: dict[str, str]) -> tuple[subprocess.Popen[str], str]:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]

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
            str(work_dir / "workspace"),
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return server, f"http://127.0.0.1:{port}"


def wait_for_server(server: subprocess.Popen[str], base_url: str) -> None:
    deadline = time.monotonic() + 20
    while True:
        if server.poll() is not None:
            raise RuntimeError("CaptionCut web server exited before becoming ready.")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, "CaptionCut web server returned an error.")
                require(b"CaptionCut" in response.read(), "Unexpected server page.")
            return
        except (OSError, urllib.error.URLError):
            if time.monotonic() >= deadline:
                raise RuntimeError("Timed out waiting for CaptionCut web server.")
            time.sleep(0.05)


def stop_server(server: subprocess.Popen[str]) -> None:
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def import_vtt(page, input_selector: str, path: Path) -> None:
    page.locator(input_selector).set_input_files(str(path))


def export_vtt(page):
    from playwright.sync_api import expect

    vtt_button = page.locator("#exportVtt")
    if vtt_button.count():
        expect(vtt_button).to_be_enabled()
        with page.expect_download() as download_info:
            vtt_button.click()
        return download_info.value

    format_selectors = ("#subtitleExportFormat", "#exportSubtitleFormat", "#exportFormat")
    for selector in format_selectors:
        format_select = page.locator(selector)
        if format_select.count():
            format_select.select_option("vtt")
            export_button = page.locator("#exportSrt")
            expect(export_button).to_be_enabled()
            with page.expect_download() as download_info:
                export_button.click()
            return download_info.value

    raise RuntimeError("Web editor has no VTT export control (#exportVtt or format selector).")


def verify_diagnostics(page, primary_path: Path, temporary: Path) -> None:
    status = page.locator("#status")

    empty_path = temporary / "empty.vtt"
    empty_path.write_bytes(b"")
    import_vtt(page, "#subtitleFile", empty_path)
    page.wait_for_function(
        "() => /空|empty|no cues|no available/i.test(document.querySelector('#status').textContent)"
    )

    malformed_path = temporary / "malformed.vtt"
    malformed_path.write_text(
        "WEBVTT\n\n"
        "first\n00:00.000 --> 00:01.000\nvalid\n\n"
        "broken-id\n00:01.000 -> 00:02.000\ninvalid timing\n",
        encoding="utf-8",
    )
    import_vtt(page, "#subtitleFile", malformed_path)
    page.wait_for_function(
        "() => /字幕块 2/.test(document.querySelector('#status').textContent)"
    )
    malformed_message = status.inner_text()
    require("broken-id" in malformed_message, f"Malformed cue identifier missing: {malformed_message}")
    require("第 8 行" in malformed_message, f"Malformed cue line number missing: {malformed_message}")

    conflicting_path = temporary / "conflicting.vtt"
    conflicting_path.write_text(
        "WEBVTT\n\n"
        "first\n00:00.000 --> 00:01.000\nvalid\n\n"
        "overlap-conflict\n00:02.000 --> 00:01.500\ninvalid range\n",
        encoding="utf-8",
    )
    import_vtt(page, "#subtitleFile", conflicting_path)
    page.wait_for_function(
        "() => /overlap-conflict/i.test(document.querySelector('#status').textContent)"
    )
    conflicting_message = status.inner_text()
    require(
        "overlap-conflict" in conflicting_message,
        f"Conflicting cue identifier missing: {conflicting_message}",
    )
    require("第 8 行" in conflicting_message, f"Conflicting cue line number missing: {conflicting_message}")
    require(
        "结束时间必须晚于开始时间" in conflicting_message,
        f"Conflicting time range diagnostic missing: {conflicting_message}",
    )
    require(primary_path.is_file(), "Primary VTT fixture unexpectedly disappeared.")


def exercise_browser(temporary: Path, environment: dict[str, str]) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("Browser smoke requires Playwright: pip install playwright") from error

    video_path = temporary / "small-video.mp4"
    primary_path = temporary / "primary.vtt"
    secondary_path = temporary / "secondary.vtt"
    primary_path.write_text(PRIMARY_VTT, encoding="utf-8")
    secondary_path.write_text(SECONDARY_VTT, encoding="utf-8")
    make_test_video(video_path, environment)

    server, base_url = start_server(temporary, environment)
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True, viewport={"width": 1280, "height": 900})
                page_errors: list[str] = []
                console_errors: list[str] = []
                http_errors: list[str] = []
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on(
                    "console",
                    lambda message: console_errors.append(
                        f"{message.text} ({message.location})"
                    )
                    if message.type == "error"
                    else None,
                )

                def record_response(response) -> None:
                    if response.status < 400:
                        return
                    request = response.request
                    try:
                        body = response.text()
                    except Exception as error:
                        body = f"<could not read response body: {error}>"
                    http_errors.append(
                        f"HTTP {response.status} {request.method} {response.url}: {body}"
                    )

                page.on("response", record_response)
                page.on(
                    "requestfailed",
                    lambda request: page_errors.append(
                        f"Request failed {request.method} {request.url}: {request.failure}"
                    )
                    if request.failure != "net::ERR_ABORTED"
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(video_path))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")

                import_vtt(page, "#subtitleFile", primary_path)
                expect(page.locator("#segments .segment")).to_have_count(2)
                primary_textareas = page.locator("#segments .segment").first.locator("textarea")
                expect(primary_textareas.last).to_have_value("你好，世界！\n第二行字幕。")

                import_vtt(page, "#secondarySubtitleFile", secondary_path)
                expect(page.locator("#segments .segment")).to_have_count(2)
                expect(page.locator("#subtitleMode")).to_have_value("bilingual")
                expect(page.locator("#segments .segment").first.locator("textarea").nth(1)).to_have_value(
                    "Hello, world!\nSecond line."
                )

                page.locator("#video").evaluate(
                    "video => { video.pause(); video.currentTime = 0.75; video.dispatchEvent(new Event('timeupdate')); }"
                )
                expect(page.locator("#captionPreview")).to_have_text(
                    "你好，世界！\n第二行字幕。\nHello, world!\nSecond line."
                )
                page.locator("#subtitleMode").select_option("primary")
                expect(page.locator("#captionPreview")).to_have_text("你好，世界！\n第二行字幕。")
                page.locator("#subtitleMode").select_option("secondary")
                expect(page.locator("#captionPreview")).to_have_text("Hello, world!\nSecond line.")
                page.locator("#subtitleMode").select_option("bilingual")

                download = export_vtt(page)
                downloaded_path = temporary / download.suggested_filename
                download.save_as(downloaded_path)
                encoded_name = urllib.parse.quote(download.suggested_filename)
                with urllib.request.urlopen(f"{base_url}/download/{encoded_name}", timeout=10) as response:
                    require(response.status == 200, "VTT download endpoint returned an error.")
                    fetched_bytes = response.read()
                require(
                    downloaded_path.read_bytes() == fetched_bytes,
                    "Browser download and fetched VTT bytes differ.",
                )
                exported_cues = parse_vtt(fetched_bytes.decode("utf-8-sig"))
                require(
                    exported_cues == EXPECTED_BILINGUAL_CUES,
                    f"VTT export changed cue timing, order, or text: {exported_cues!r}",
                )
                ffmpeg_readback = temporary / "ffmpeg-readback.vtt"
                run(
                    [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(downloaded_path),
                        "-map",
                        "0:s:0",
                        "-c:s",
                        "copy",
                        "-f",
                        "webvtt",
                        str(ffmpeg_readback),
                    ],
                    environment,
                )
                require(
                    parse_vtt(ffmpeg_readback.read_text(encoding="utf-8")) == EXPECTED_BILINGUAL_CUES,
                    "FFmpeg could not read the exported WebVTT content correctly.",
                )
                require(
                    not console_errors,
                    "Browser reported console errors:\n"
                    + "\n".join(console_errors)
                    + ("\nHTTP errors:\n" + "\n".join(http_errors) if http_errors else ""),
                )

                verify_diagnostics(page, primary_path, temporary)
                require(not page_errors, "Browser reported page or HTTP 5xx errors:\n" + "\n".join(page_errors))
            finally:
                browser.close()
    finally:
        stop_server(server)


def main() -> int:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required to create the short browser-test video.")

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="captioncut-webvtt-export-", dir=temporary_root) as directory:
        temporary = Path(directory)
        environment = make_environment(temporary)
        exercise_browser(temporary, environment)

    print("WebVTT browser smoke passed: Chinese bilingual cues preview and round-trip through export.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, TimeoutError) as error:
        print(f"WebVTT browser smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
