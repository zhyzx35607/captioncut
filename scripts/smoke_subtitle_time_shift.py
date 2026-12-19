#!/usr/bin/env python3
"""Exercise subtitle time shifting in the CLI and browser editor."""

from __future__ import annotations

import argparse
import json
import os
import shutil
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
COMMAND_EVIDENCE: list[dict[str, Any]] = []
EVIDENCE_PATH: Path | None = None
SOURCE_SRT = (
    "1\n00:00:00,125 --> 00:00:00,625\n第一条字幕\n第一条第二行\n\n"
    "2\n00:00:01,125 --> 00:00:01,625\n第二条字幕\n第二条第二行\n"
)

sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import SubtitleCue, read_srt  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def save_command_evidence() -> None:
    if EVIDENCE_PATH is not None:
        EVIDENCE_PATH.write_text(
            json.dumps(COMMAND_EVIDENCE, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def record_command(
    command: list[str],
    *,
    returncode: int | None,
    stdout: str = "",
    stderr: str = "",
    cwd: Path = PROJECT_ROOT,
    stderr_merged: bool = False,
) -> dict[str, Any]:
    evidence: dict[str, Any] = {
        "command": command,
        "cwd": str(cwd),
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
    }
    if stderr_merged:
        evidence["stderr_merged_into_stdout"] = True
    COMMAND_EVIDENCE.append(evidence)
    save_command_evidence()
    return evidence


def run(
    command: list[str], environment: dict[str, str], *, timeout: int = 90
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    record_command(
        command,
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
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
        SubtitleCue(max(0, 0.125 + offset), 0.625 + offset, "第一条字幕\n第一条第二行"),
        SubtitleCue(1.125 + offset, 1.625 + offset, "第二条字幕\n第二条第二行"),
    ]


def make_video(path: Path, environment: dict[str, str]) -> None:
    run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=25:d=3",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-t",
            "3",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:a",
            "aac",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ],
        environment,
    )
    probe = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ],
        environment,
    )
    metadata = json.loads(probe.stdout)
    video_streams = [
        stream
        for stream in metadata.get("streams", [])
        if stream.get("codec_type") == "video"
    ]
    audio_streams = [
        stream
        for stream in metadata.get("streams", [])
        if stream.get("codec_type") == "audio"
    ]
    require(len(video_streams) == 1, f"Generated video has invalid streams: {metadata}")
    require(len(audio_streams) == 1, f"Generated video has invalid audio: {metadata}")
    stream = video_streams[0]
    require(stream.get("codec_name") == "h264", f"Expected H.264 video: {metadata}")
    require(stream.get("width") == 320 and stream.get("height") == 180, str(metadata))
    require(float(metadata["format"]["duration"]) >= 2.9, str(metadata))
    run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        environment,
    )


def check_cli(
    source: Path,
    work_dir: Path,
    artifact_dir: Path,
    environment: dict[str, str],
) -> dict[str, Path]:
    original_bytes = source.read_bytes()
    outputs: dict[str, Path] = {}
    for label, offset, expected in (
        ("zero", "0", expected_cues(0)),
        ("positive", "+0.250", expected_cues(0.25)),
        ("negative", "-0.250", expected_cues(-0.25)),
    ):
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
                offset,
            ],
            environment,
        )
        require(output.is_file(), f"CLI {label} offset did not write an SRT")
        assert_cues_equal(read_srt(output), expected, label=f"CLI {label} offset")
        shutil.copy2(output, artifact_dir / output.name)
        outputs[label] = output

    removed_output = work_dir / "cli-all-removed.srt"
    removed_result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "shift-subtitles",
            str(source),
            str(removed_output),
            "--offset",
            "-2.0",
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
    )
    record_command(
        [
            sys.executable,
            "-m",
            "captioncut",
            "shift-subtitles",
            str(source),
            str(removed_output),
            "--offset",
            "-2.0",
        ],
        returncode=removed_result.returncode,
        stdout=removed_result.stdout,
        stderr=removed_result.stderr,
    )
    require(removed_result.returncode != 0, "CLI accepted an offset removing every cue")
    require(
        "全部 2 条字幕都位于零点之前" in removed_result.stderr,
        f"CLI all-removed diagnostic is missing: {removed_result.stderr}",
    )
    require(not removed_output.exists(), "CLI wrote output after removing every cue")
    require(source.read_bytes() == original_bytes, "CLI modified the input subtitle file")
    return outputs


def available_port() -> int:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        return int(port_socket.getsockname()[1])


def start_server(
    work_dir: Path, environment: dict[str, str]
) -> tuple[subprocess.Popen[bytes], str, dict[str, Any]]:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    command = [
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
    ]
    server_log_path = work_dir / "web-server.log"
    with server_log_path.open("w", encoding="utf-8") as server_log:
        server = subprocess.Popen(
            command,
            cwd=PROJECT_ROOT,
            env=environment,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
    evidence = record_command(
        command,
        returncode=None,
        stdout="Server started; complete log captured after shutdown.",
        cwd=PROJECT_ROOT,
        stderr_merged=True,
    )
    evidence["log_path"] = str(server_log_path)
    save_command_evidence()
    return server, base_url, evidence


def wait_for_server(server: subprocess.Popen[bytes], base_url: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(
                f"CaptionCut web server exited with code {server.returncode}"
            )
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, "CaptionCut web server returned an error")
                require(b"CaptionCut" in response.read(), "Unexpected server page")
            return
        except (OSError, urllib.error.URLError):
            time.sleep(0.05)
    raise RuntimeError("Timed out waiting for CaptionCut web server")


def stop_server(
    server: subprocess.Popen[bytes], evidence: dict[str, Any], log_path: Path
) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    evidence["returncode"] = server.returncode
    evidence["stdout"] = log_path.read_text(encoding="utf-8", errors="replace")
    save_command_evidence()


def set_video_time(page: Any, timestamp: float, expected_text: str) -> None:
    page.locator("#video").evaluate(
        "(video, time) => { video.pause(); video.currentTime = time; }", timestamp
    )
    page.wait_for_function(
        "({time, text}) => { const video = document.querySelector('#video'); "
        "const caption = document.querySelector('#captionPreview'); "
        "return video && caption && !video.seeking && "
        "Math.abs(video.currentTime - time) < 0.15 && "
        "caption.textContent === text; }",
        arg={"time": timestamp, "text": expected_text},
        timeout=10_000,
    )


def export_srt(page: Any, destination: Path) -> None:
    page.locator("#subtitleExportFormat").select_option("srt")
    with page.expect_download(timeout=20_000) as download_info:
        page.locator("#exportSrt").click()
    download_info.value.save_as(destination)


def check_web(
    source: Path,
    video: Path,
    work_dir: Path,
    artifact_dir: Path,
    environment: dict[str, str],
    cli_outputs: dict[str, Path],
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Web smoke requires the Python Playwright package; install it in the "
            "project environment, then install Chromium separately if needed."
        ) from error

    server, base_url, server_evidence = start_server(work_dir, environment)
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch()
            except Exception as error:
                raise RuntimeError(
                    "Playwright Chromium is unavailable; install the browser separately "
                    "with `playwright install chromium` and rerun this smoke."
                ) from error
            try:
                page = browser.new_page(accept_downloads=True)
                console_errors: list[str] = []
                page_errors: list[str] = []
                http_errors: list[str] = []
                page.on(
                    "console",
                    lambda message: console_errors.append(
                        f"{message.text} ({message.location.get('url', '')})"
                    )
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on(
                    "response",
                    lambda response: http_errors.append(
                        f"{response.status} {response.url}"
                    )
                    if response.status >= 400
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(video))
                page.wait_for_function(
                    "() => { const video = document.querySelector('#video'); "
                    "return video && video.readyState >= 2 && video.videoWidth === 320; }",
                    timeout=20_000,
                )
                page.locator("#subtitleFile").set_input_files(str(source))
                expect(page.locator("#segments .segment")).to_have_count(2)
                expect(page.locator("#exportSrt")).to_be_enabled()

                for label, offset, checks in (
                    (
                        "zero",
                        "0.000",
                        ((0.124, ""), (0.125, "第一条字幕\n第一条第二行"), (0.625, "")),
                    ),
                    (
                        "positive",
                        "+0.250",
                        ((0.374, ""), (0.375, "第一条字幕\n第一条第二行"), (0.875, "")),
                    ),
                    (
                        "negative",
                        "-0.250",
                        ((0.05, "第一条字幕\n第一条第二行"), (0.375, "")),
                    ),
                ):
                    page.locator("#offset").fill(offset)
                    normalized_offset = float(offset)
                    expect(page.locator("#offsetStatus")).to_contain_text(
                        f"整体偏移 {normalized_offset:.3f} 秒"
                    )
                    if label == "positive":
                        expect(page.locator("#offsetStatus")).to_contain_text(
                            "起点跨零裁切 0 条，零点前移除 0 条"
                        )
                    if label == "negative":
                        expect(page.locator("#offsetStatus")).to_contain_text(
                            "首条有效字幕从 0.000 秒开始；起点跨零裁切 1 条"
                        )
                    for timestamp, caption in checks:
                        set_video_time(page, timestamp, caption)
                        if label == "negative" and timestamp == 0.05:
                            page.screenshot(
                                path=str(artifact_dir / "negative-offset-preview.png"),
                                full_page=True,
                            )

                    if label == "negative":
                        set_video_time(page, 0.875, "第二条字幕\n第二条第二行")
                    downloaded = artifact_dir / f"web-{label}.srt"
                    export_srt(page, downloaded)
                    assert_cues_equal(
                        read_srt(downloaded),
                        read_srt(cli_outputs[label]),
                        label=f"Web {label} SRT vs CLI",
                    )
                    require(
                        downloaded.read_bytes() == cli_outputs[label].read_bytes(),
                        f"Web {label} SRT bytes differ from CLI output",
                    )

                page.locator("#offset").fill("-2.000")
                expect(page.locator("#offsetStatus")).to_contain_text(
                    "整体偏移 -2.000 秒后没有有效字幕；零点前移除 2 条"
                )
                expect(page.locator("#captionPreview")).to_be_empty()
                expect(page.locator("#exportSrt")).to_be_disabled()
                page.screenshot(
                    path=str(artifact_dir / "all-cues-removed.png"), full_page=True
                )
                require(not console_errors, f"Browser console errors: {console_errors}")
                require(not page_errors, f"Browser page errors: {page_errors}")
                require(not http_errors, f"Browser HTTP 5xx responses: {http_errors}")
            finally:
                browser.close()
    finally:
        stop_server(server, server_evidence, work_dir / "web-server.log")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="preserve CLI outputs, browser downloads, screenshots, and a JSON summary",
    )
    args = parser.parse_args()
    missing = [binary for binary in ("ffmpeg", "ffprobe") if shutil.which(binary) is None]
    require(not missing, f"Required media tools are missing: {', '.join(missing)}")
    environment = make_environment()
    temporary_root = Path(
        os.environ.get("TMPDIR") or tempfile.gettempdir()
    ).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    work_dir = Path(
        tempfile.mkdtemp(prefix="captioncut-subtitle-time-shift-", dir=temporary_root)
    )
    artifact_dir = (
        args.artifacts_dir.expanduser().resolve()
        if args.artifacts_dir
        else work_dir / "artifacts"
    )
    try:
        artifact_dir.relative_to(temporary_root)
    except ValueError as error:
        raise RuntimeError(
            f"Artifacts must be saved under TMPDIR ({temporary_root}): {artifact_dir}"
        ) from error
    artifact_dir.mkdir(parents=True, exist_ok=True)
    global EVIDENCE_PATH
    EVIDENCE_PATH = artifact_dir / "command-evidence.json"
    save_command_evidence()
    source = work_dir / "input.srt"
    video = work_dir / "sample.mp4"
    source.write_text(SOURCE_SRT, encoding="utf-8")
    original_bytes = source.read_bytes()
    make_video(video, environment)
    cli_outputs = check_cli(source, work_dir, artifact_dir, environment)
    check_web(source, video, work_dir, artifact_dir, environment, cli_outputs)
    require(source.read_bytes() == original_bytes, "Web smoke modified the input SRT")
    (artifact_dir / "summary.json").write_text(
        json.dumps(
            {
                "passed": True,
                "fixtures": [str(source), str(video)],
                "checks": [
                    "ffmpeg-generated H.264 fixture and ffprobe/decode validation",
                    "CLI zero, positive, negative, and all-cues-removed offsets",
                    "web preview, SRT download parity, and all-cues-removed state",
                    "source subtitle remains unchanged",
                    "browser console, page, and HTTP 5xx errors are absent",
                ],
                "cli_outputs": [f"cli-{label}.srt" for label in cli_outputs],
                "web_outputs": [
                    "web-zero.srt",
                    "web-positive.srt",
                    "web-negative.srt",
                ],
                "screenshots": [
                    "negative-offset-preview.png",
                    "all-cues-removed.png",
                ],
                "command_evidence": "command-evidence.json",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print("Subtitle time-shift smoke passed: CLI, web preview, and SRT export.")
    print(f"Fixtures and artifacts saved under TMPDIR: {work_dir}")
    print(f"Artifacts saved to: {artifact_dir}")
    print("Complete observed command/output evidence:")
    print(
        json.dumps(COMMAND_EVIDENCE, ensure_ascii=False, indent=2)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
