#!/usr/bin/env python3
"""Verify whole-track subtitle shifting through the CLI and web editor."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
VIDEO_SAMPLE = PROJECT_ROOT / "tests" / "fixtures" / "sample.mp4"
OFFSETS = (0.25, -0.25)
SOURCE_SRT = (
    "1\n00:00:00,750 --> 00:00:01,000\nFIRST SHIFT CHECK\n\n"
    "2\n00:00:01,750 --> 00:00:02,250\nSECOND SHIFT CHECK\n"
)

sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import SubtitleCue, parse_srt, parse_vtt, read_srt  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def run(
    command: list[str], environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def assert_cues_equal(
    actual: list[SubtitleCue], expected: list[SubtitleCue], *, label: str
) -> None:
    require(
        len(actual) == len(expected),
        f"{label}: expected {len(expected)} cues, got {len(actual)}",
    )
    for index, (actual_cue, expected_cue) in enumerate(
        zip(actual, expected, strict=True), 1
    ):
        require(
            abs(actual_cue.start - expected_cue.start) <= 0.001
            and abs(actual_cue.end - expected_cue.end) <= 0.001
            and actual_cue.text == expected_cue.text,
            f"{label}: cue {index} differs: expected {expected_cue}, got {actual_cue}",
        )


def expected_cues(offset: float) -> list[SubtitleCue]:
    return [
        SubtitleCue(0.75 + offset, 1.0 + offset, "FIRST SHIFT CHECK"),
        SubtitleCue(1.75 + offset, 2.25 + offset, "SECOND SHIFT CHECK"),
    ]


def check_cli(source: Path, work_dir: Path, environment: dict[str, str]) -> None:
    original_bytes = source.read_bytes()
    for offset in OFFSETS:
        label = "positive" if offset > 0 else "negative"
        output = work_dir / f"cli-{label}.srt"
        run(
            [
                sys.executable,
                "-m",
                "captioncut",
                "shift-subtitles",
                str(source),
                str(output),
                "--offset",
                f"{offset:+g}",
            ],
            environment,
        )
        require(output.is_file(), f"CLI {label} offset did not create its output SRT")
        assert_cues_equal(
            read_srt(output), expected_cues(offset), label=f"CLI {label} offset"
        )
    require(
        source.read_bytes() == original_bytes, "CLI modified the source subtitle file"
    )


def available_port() -> int:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        return int(port_socket.getsockname()[1])


def start_server(
    work_dir: Path, environment: dict[str, str]
) -> tuple[subprocess.Popen[bytes], str]:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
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
            str(work_dir / "web-workspace"),
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    return server, base_url


def wait_for_server(server: subprocess.Popen[bytes], base_url: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(
                f"CaptionCut web server exited with code {server.returncode}"
            )
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(
                    response.status == 200, "CaptionCut web server returned an error"
                )
                require(
                    b"CaptionCut" in response.read(),
                    "Unexpected CaptionCut server page",
                )
            return
        except (OSError, urllib.error.URLError):
            time.sleep(0.05)
    raise RuntimeError("Timed out waiting for CaptionCut web server")


def stop_server(server: subprocess.Popen[bytes]) -> None:
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def set_video_time(page: Any, timestamp: float) -> None:
    page.locator("#video").evaluate(
        "(video, time) => { video.pause(); video.currentTime = time; }", timestamp
    )
    page.wait_for_function(
        "time => { const video = document.querySelector('#video'); "
        "return video && !video.seeking && Math.abs(video.currentTime - time) < 0.15; }",
        arg=timestamp,
    )


def export_subtitles(page: Any, fmt: str, destination: Path) -> list[SubtitleCue]:
    page.locator("#subtitleExportFormat").select_option(fmt)
    with page.expect_download(timeout=20_000) as download_info:
        page.locator("#exportSrt").click()
    download_info.value.save_as(destination)
    if fmt == "srt":
        return parse_srt(destination.read_text(encoding="utf-8-sig"))
    return parse_vtt(destination.read_text(encoding="utf-8-sig"))


def check_web(
    source: Path,
    work_dir: Path,
    environment: dict[str, str],
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Web smoke requires the Python Playwright package"
        ) from error

    server, base_url = start_server(work_dir, environment)
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                console_errors: list[str] = []
                page_errors: list[str] = []
                http_errors: list[str] = []

                def record_console(message: Any) -> None:
                    if message.type == "error":
                        console_errors.append(message.text)

                def record_response(response: Any) -> None:
                    if response.status >= 500:
                        http_errors.append(f"{response.status} {response.url}")

                page.on("console", record_console)
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on("response", record_response)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(VIDEO_SAMPLE))
                page.wait_for_function(
                    "() => { const video = document.querySelector('#video'); "
                    "return video && video.readyState >= 2 && video.videoWidth > 0; }",
                    timeout=20_000,
                )
                page.locator("#subtitleFile").set_input_files(str(source))
                expect(page.locator("#segments .segment")).to_have_count(2)
                expect(page.locator("#exportSrt")).to_be_enabled()

                for offset in OFFSETS:
                    label = "positive" if offset > 0 else "negative"
                    page.locator("#offset").fill(f"{offset:+g}")
                    status_start = 0.75 + offset
                    expect(page.locator("#offsetStatus")).to_contain_text(
                        f"整体偏移 {offset:.3f} 秒"
                    )
                    expect(page.locator("#offsetStatus")).to_contain_text(
                        f"首条有效字幕从 {status_start:.3f} 秒开始"
                    )

                    if offset > 0:
                        set_video_time(page, 1.875)
                        expect(page.locator("#captionPreview")).to_be_empty()
                        set_video_time(page, 2.375)
                    else:
                        set_video_time(page, 2.125)
                        expect(page.locator("#captionPreview")).to_be_empty()
                        set_video_time(page, 1.625)
                    expect(page.locator("#captionPreview")).to_have_text(
                        "SECOND SHIFT CHECK"
                    )

                    exported: dict[str, list[SubtitleCue]] = {}
                    for fmt in ("srt", "vtt"):
                        path = work_dir / f"web-{label}.{fmt}"
                        exported[fmt] = export_subtitles(page, fmt, path)
                        assert_cues_equal(
                            exported[fmt],
                            expected_cues(offset),
                            label=f"Web {label} {fmt.upper()} export",
                        )
                    assert_cues_equal(
                        exported["vtt"],
                        exported["srt"],
                        label=f"Web {label} SRT/VTT consistency",
                    )
                require(not console_errors, f"Browser console errors: {console_errors}")
                require(not page_errors, f"Browser page errors: {page_errors}")
                require(not http_errors, f"Browser HTTP 5xx responses: {http_errors}")
            finally:
                browser.close()
    finally:
        stop_server(server)


def main() -> int:
    require(VIDEO_SAMPLE.is_file(), f"Browser video fixture is missing: {VIDEO_SAMPLE}")
    environment = make_environment()
    with tempfile.TemporaryDirectory(
        prefix="captioncut-batch-time-shift-"
    ) as temporary:
        work_dir = Path(temporary)
        source = work_dir / "input.srt"
        source.write_text(SOURCE_SRT, encoding="utf-8")
        check_cli(source, work_dir, environment)
        check_web(source, work_dir, environment)
    print("Batch time-shift smoke passed: CLI, web preview, SRT, and VTT.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
