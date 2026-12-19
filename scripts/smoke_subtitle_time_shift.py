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
    command: list[str],
    environment: dict[str, str],
    *,
    timeout: int = 90,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or ""
        stderr = error.stderr or ""
        evidence = record_command(
            command,
            returncode=None,
            stdout=stdout.decode("utf-8", errors="replace")
            if isinstance(stdout, bytes)
            else stdout,
            stderr=stderr.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes)
            else stderr,
        )
        evidence["timed_out_after_seconds"] = timeout
        save_command_evidence()
        raise
    record_command(
        command,
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
    )
    if check and result.returncode != 0:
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
            round(actual_cue.start * 1000) == round(expected_cue.start * 1000)
            and round(actual_cue.end * 1000) == round(expected_cue.end * 1000)
            and actual_cue.text == expected_cue.text,
            f"{label}: cue {index} differs: expected {expected_cue}, got {actual_cue}",
        )


def expected_cues(offset: float) -> list[SubtitleCue]:
    return [
        SubtitleCue(max(0, start + offset), end + offset, text)
        for start, end, text in (
            (0.125, 0.625, "第一条字幕\n第一条第二行"),
            (1.125, 1.625, "第二条字幕\n第二条第二行"),
        )
        if end + offset > 0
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
    for label, offset, clipped_count, dropped_count in (
        ("zero", "0", 0, 0),
        ("positive", "+0.250", 0, 0),
        ("negative", "-0.250", 1, 0),
        ("partial", "-0.625", 0, 1),
    ):
        output = work_dir / f"cli-{label}.srt"
        result = run(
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
        assert_cues_equal(
            read_srt(output), expected_cues(float(offset)), label=f"CLI {label} offset"
        )
        require(
            f"字幕偏移：{float(offset):+.3f} 秒；共 2 条字幕。" in result.stdout,
            f"CLI {label} offset summary is incorrect: {result.stdout}",
        )
        require(
            f"跨越零点并从 0 秒开始：{clipped_count} 条字幕。" in result.stdout,
            f"CLI {label} clipped count is incorrect: {result.stdout}",
        )
        require(
            f"完全位于零点之前并丢弃：{dropped_count} 条字幕。" in result.stdout,
            f"CLI {label} dropped count is incorrect: {result.stdout}",
        )
        if label == "partial":
            require(
                output.read_text(encoding="utf-8").splitlines()[0] == "1",
                "CLI did not renumber the retained cue after removing the first cue",
            )
        shutil.copy2(output, artifact_dir / output.name)
        outputs[label] = output

    removed_output = work_dir / "cli-all-removed.srt"
    removed_result = run(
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
        environment,
        check=False,
    )
    require(removed_result.returncode != 0, "CLI accepted an offset removing every cue")
    require(
        "全部 2 条字幕都位于零点之前" in removed_result.stderr,
        f"CLI all-removed diagnostic is missing: {removed_result.stderr}",
    )
    require(not removed_output.exists(), "CLI wrote output after removing every cue")
    require(
        source.read_bytes() == original_bytes, "CLI modified the input subtitle file"
    )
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
                require(
                    response.status == 200, "CaptionCut web server returned an error"
                )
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


def click_second_cue_preview(page: Any, timestamp: float) -> dict[str, Any]:
    page.get_by_role("button", name="预览第 2 条字幕对应片段", exact=True).click()
    page.wait_for_function(
        "({time, text}) => { const video = document.querySelector('#video'); "
        "const caption = document.querySelector('#captionPreview'); "
        "return video && caption && !video.paused && !video.seeking && "
        "video.currentTime >= time && video.currentTime < time + 0.5 && "
        "caption.textContent === text; }",
        arg={"time": timestamp, "text": "第二条字幕\n第二条第二行"},
        timeout=10_000,
    )
    observed_time = page.locator("#video").evaluate(
        "video => { const time = video.currentTime; video.pause(); return time; }"
    )
    require(
        timestamp <= observed_time < timestamp + 0.5,
        f"Second-cue playback left its subtitle interval at {observed_time:.3f}s",
    )
    return {
        "expected_time": timestamp,
        "observed_time": observed_time,
        "caption": page.locator("#captionPreview").text_content(),
    }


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
    browser_evidence: dict[str, Any],
) -> None:
    browser_evidence["stage"] = "initialization"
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
            browser_evidence["stage"] = "launch"
            try:
                browser = playwright.chromium.launch()
            except Exception as error:
                raise RuntimeError(
                    "Playwright Chromium is unavailable; verify that the preinstalled "
                    "browser is visible through PLAYWRIGHT_BROWSERS_PATH and rerun this smoke."
                ) from error
            page = None
            try:
                page = browser.new_page(accept_downloads=True)
                console_errors = browser_evidence["console_errors"]
                page_errors = browser_evidence["page_errors"]
                http_errors = browser_evidence["http_errors"]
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
                browser_evidence["stage"] = "fixture-import"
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
                expect(
                    page.get_by_role(
                        "table", name="整体偏移前后字幕起止时间（秒）", exact=True
                    )
                ).to_be_visible()

                for label, offset, clipped_count, dropped_count, checks in (
                    (
                        "zero",
                        "0.000",
                        0,
                        0,
                        ((0.124, ""), (0.125, "第一条字幕\n第一条第二行"), (0.625, "")),
                    ),
                    (
                        "positive",
                        "+0.250",
                        0,
                        0,
                        ((0.374, ""), (0.375, "第一条字幕\n第一条第二行"), (0.875, "")),
                    ),
                    (
                        "negative",
                        "-0.250",
                        1,
                        0,
                        ((0.05, "第一条字幕\n第一条第二行"), (0.375, "")),
                    ),
                    (
                        "partial",
                        "-0.625",
                        0,
                        1,
                        ((0.499, ""), (0.500, "第二条字幕\n第二条第二行"), (1.000, "")),
                    ),
                ):
                    browser_evidence["stage"] = f"{label}-offset"
                    page.locator("#offset").fill(offset)
                    normalized_offset = float(offset)
                    expect(page.locator("#offsetStatus")).to_contain_text(
                        f"整体偏移 {normalized_offset:.3f} 秒"
                    )
                    first_start = expected_cues(normalized_offset)[0].start
                    expect(page.locator("#offsetStatus")).to_contain_text(
                        f"首条有效字幕从 {first_start:.3f} 秒开始；"
                        f"起点跨零裁切 {clipped_count} 条，零点前移除 {dropped_count} 条"
                    )
                    comparison_rows = page.locator("#offsetComparisonBody tr")
                    expect(comparison_rows).to_have_count(2)
                    expected_rows = []
                    for cue_index, cue in enumerate(expected_cues(0)):
                        shifted_start = cue.start + normalized_offset
                        shifted_end = cue.end + normalized_offset
                        dropped = shifted_end <= 0
                        expected_cells = [
                            f"{cue_index + 1}. {cue.text}",
                            f"{cue.start:.3f}",
                            f"{cue.end:.3f}",
                            "—" if dropped else f"{max(0, shifted_start):.3f}",
                            "—" if dropped else f"{shifted_end:.3f}",
                            "零点前移除（不输出）"
                            if dropped
                            else "跨零裁切"
                            if shifted_start < 0
                            else "保留",
                        ]
                        expect(
                            comparison_rows.nth(cue_index).locator("td")
                        ).to_have_text(expected_cells)
                        expected_rows.append(expected_cells)
                    browser_evidence["comparison_checks"].append(
                        {"offset": normalized_offset, "rows": expected_rows}
                    )
                    for timestamp, caption in checks:
                        set_video_time(page, timestamp, caption)
                        if label == "negative" and timestamp == 0.05:
                            page.screenshot(
                                path=str(artifact_dir / "negative-offset-preview.png"),
                                full_page=True,
                            )
                        if label == "partial" and timestamp == 0.500:
                            page.screenshot(
                                path=str(artifact_dir / "partial-cues-removed.png"),
                                full_page=True,
                            )

                    if label in {"positive", "negative"}:
                        browser_evidence["seek_checks"].append(
                            {
                                "offset": normalized_offset,
                                **click_second_cue_preview(
                                    page, 1.125 + normalized_offset
                                ),
                            }
                        )
                        page.screenshot(
                            path=str(artifact_dir / f"{label}-offset-seek.png"),
                            full_page=True,
                        )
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

                browser_evidence["stage"] = "all-cues-removed"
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
                require(not http_errors, f"Browser HTTP errors: {http_errors}")
                browser_evidence["stage"] = "complete"
            except Exception:
                if page is not None and not page.is_closed():
                    try:
                        failure_screenshot = artifact_dir / "failure.png"
                        page.screenshot(path=str(failure_screenshot), full_page=True)
                        browser_evidence["failure_screenshot"] = failure_screenshot.name
                    except Exception as screenshot_error:
                        browser_evidence["screenshot_error"] = str(screenshot_error)
                raise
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
    environment = make_environment()
    temporary_root = (
        Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    )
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
    browser_evidence: dict[str, Any] = {
        "console_errors": [],
        "page_errors": [],
        "http_errors": [],
        "seek_checks": [],
        "comparison_checks": [],
    }
    summary: dict[str, Any] = {
        "passed": False,
        "stage": "fixtures",
        "fixtures": [str(source), str(video)],
        "checks": [],
        "browser": browser_evidence,
        "command_evidence": "command-evidence.json",
    }
    try:
        missing = [
            binary for binary in ("ffmpeg", "ffprobe") if shutil.which(binary) is None
        ]
        require(not missing, f"Required media tools are missing: {', '.join(missing)}")
        source.write_text(SOURCE_SRT, encoding="utf-8")
        original_bytes = source.read_bytes()
        make_video(video, environment)
        summary["checks"].append(
            "ffmpeg-generated H.264 fixture and ffprobe/decode validation"
        )
        summary["stage"] = "cli"
        cli_outputs = check_cli(source, work_dir, artifact_dir, environment)
        summary["checks"].append(
            "CLI zero, positive, negative, partial-removal, and all-cues-removed offsets"
        )
        summary["stage"] = "web"
        check_web(
            source,
            video,
            work_dir,
            artifact_dir,
            environment,
            cli_outputs,
            browser_evidence,
        )
        summary["checks"].extend(
            [
                "web boundary preview, real seek controls, and SRT download parity",
                "web partial-removal and all-cues-removed states",
                "browser console, page, and HTTP errors are absent",
            ]
        )
        summary["stage"] = "source-integrity"
        require(
            source.read_bytes() == original_bytes, "Web smoke modified the input SRT"
        )
        summary["checks"].append("source subtitle remains unchanged")
        summary["stage"] = "complete"
        summary["passed"] = True
    except Exception as error:
        summary["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        summary["cli_outputs"] = sorted(
            path.name for path in artifact_dir.glob("cli-*.srt")
        )
        summary["web_outputs"] = sorted(
            path.name for path in artifact_dir.glob("web-*.srt")
        )
        summary["screenshots"] = sorted(
            path.name for path in artifact_dir.glob("*.png")
        )
        save_command_evidence()
        (artifact_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(
            "Subtitle time-shift smoke passed: CLI, web preview, and SRT export."
            if summary["passed"]
            else "Subtitle time-shift smoke failed; inspect summary.json for details."
        )
        print(f"Fixtures and artifacts saved under TMPDIR: {work_dir}")
        print(f"Artifacts saved to: {artifact_dir}")
        print("Complete observed command/output evidence:")
        print(json.dumps(COMMAND_EVIDENCE, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
