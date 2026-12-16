#!/usr/bin/env python3
"""端到端检查命令行与网页中的双锚点字幕校正。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import SubtitleCue, parse_srt, parse_vtt, read_srt  # noqa: E402

SOURCE_A = 10.0
TARGET_A = 12.0
SOURCE_B = 70.0
TARGET_B = 75.0
SHIFT = 1.25
VIDEO_DURATION = 90

FIXTURE_TEXT = """1
00:00:05,000 --> 00:00:08,000
星港留在身后。

2
00:00:10,000 --> 00:00:12,000
信标亮起。

3
00:00:20,000 --> 00:00:23,000
飞船穿过星云。

4
00:00:30,000 --> 00:00:33,000
远方传来微弱的信号。
驾驶员调整航向。

5
00:00:45,000 --> 00:00:47,500
船舱灯光渐暗。

6
00:01:00,000 --> 00:01:02,000
引擎恢复平稳。

7
00:01:10,000 --> 00:01:12,000
晨光出现在航线尽头。

8
00:01:22,000 --> 00:01:24,000
旅程仍将继续。
"""

ARTIFACT_DIR: Path
COMMAND_LOG: Path
COMMANDS: list[dict[str, Any]] = []


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def record_command(
    command: list[str],
    *,
    returncode: int,
    stdout: str,
    stderr: str,
    label: str | None,
) -> None:
    entry = {
        "label": label,
        "command": command,
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
    }
    COMMANDS.append(entry)
    with COMMAND_LOG.open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def run(
    command: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: Path = PROJECT_ROOT,
    timeout: int = 180,
    label: str | None = None,
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    if env:
        environment.update(env)
    result = subprocess.run(
        command,
        cwd=cwd,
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
        label=label,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_playwright(*, bootstrap: bool) -> None:
    if bootstrap:
        os.environ.setdefault(
            "PLAYWRIGHT_BROWSERS_PATH",
            str(Path.home() / ".cache" / "ms-playwright"),
        )
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("请先在临时虚拟环境中安装项目开发依赖 Playwright。") from None

    with sync_playwright() as playwright:
        executable = Path(playwright.chromium.executable_path)
    if not executable.is_file():
        raise RuntimeError(
            "找不到 Playwright Chromium；请配置 PLAYWRIGHT_BROWSERS_PATH 指向预装浏览器，"
            "本脚本不会下载浏览器。"
        )


def expected_retimed(cues: list[SubtitleCue]) -> list[SubtitleCue]:
    slope = (TARGET_B - TARGET_A) / (SOURCE_B - SOURCE_A)
    return [
        SubtitleCue(
            TARGET_A + (cue.start - SOURCE_A) * slope,
            TARGET_A + (cue.end - SOURCE_A) * slope,
            cue.text,
        )
        for cue in cues
    ]


def expected_shifted(cues: list[SubtitleCue]) -> list[SubtitleCue]:
    return [
        SubtitleCue(cue.start + SHIFT, cue.end + SHIFT, cue.text)
        for cue in cues
    ]


def read_subtitles(path: Path) -> list[SubtitleCue]:
    content = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".vtt":
        return parse_vtt(content)
    return parse_srt(content)


def verify_cues(
    path: Path,
    actual: list[SubtitleCue],
    expected: list[SubtitleCue],
    *,
    label: str,
) -> None:
    require(
        len(actual) == len(expected),
        f"{label}: expected {len(expected)} cues, found {len(actual)}.",
    )
    require(actual == sorted(actual, key=lambda cue: cue.start), f"{label}: cue order changed.")
    for index, (found, wanted) in enumerate(zip(actual, expected, strict=True), 1):
        require(
            math.isclose(found.start, wanted.start, rel_tol=0, abs_tol=0.0011)
            and math.isclose(found.end, wanted.end, rel_tol=0, abs_tol=0.0011),
            f"{label}: cue {index} time mismatch, expected "
            f"{wanted.start:.3f}–{wanted.end:.3f}, got {found.start:.3f}–{found.end:.3f}.",
        )
        require(
            found.text == wanted.text,
            f"{label}: cue {index} text or order changed, expected {wanted.text!r}, "
            f"got {found.text!r}.",
        )
        require(
            found.start >= 0 and found.end > found.start,
            f"{label}: cue {index} has invalid times {found.start}–{found.end}.",
        )
    require(
        any("\n" in cue.text for cue in actual),
        f"{label}: multiline subtitle text was not retained.",
    )
    require(path.is_file() and path.stat().st_size > 0, f"{label}: output file is empty.")


def available_port() -> int:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        return int(port_socket.getsockname()[1])


def wait_for_server(server: subprocess.Popen[bytes], base_url: str) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(
                f"CaptionCut Web server exited with status {server.returncode}."
            )
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, f"Web server returned HTTP {response.status}.")
                require(b"CaptionCut" in response.read(), "Web page did not contain CaptionCut.")
                return
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"Web server returned HTTP {error.code}.") from error
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    raise RuntimeError("CaptionCut Web server did not start within 30 seconds.")


def save_download(page: Any, selector: str, output: Path) -> Path:
    with page.expect_download(timeout=30_000) as download_info:
        page.locator(selector).click()
    download = download_info.value
    target = output / download.suggested_filename
    if target.exists():
        target = output / f"{target.stem}-copy{target.suffix}"
    download.save_as(str(target))
    require(target.is_file() and target.stat().st_size > 0, f"Download is empty: {target}")
    return target


def check_web(
    *,
    video_path: Path,
    subtitles_path: Path,
    expected: list[SubtitleCue],
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    workspace = ARTIFACT_DIR / "web-workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    downloads = ARTIFACT_DIR / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    screenshots = ARTIFACT_DIR / "screenshots"
    screenshots.mkdir(parents=True, exist_ok=True)
    screenshot_path = screenshots / "two-anchor-preview.png"
    browser_errors: list[str] = []
    http_errors: list[str] = []
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    server_log_path = ARTIFACT_DIR / "web-server.log"
    server_log = server_log_path.open("wb")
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
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(
                    accept_downloads=True,
                    viewport={"width": 1440, "height": 1000},
                )
                page.on(
                    "console",
                    lambda message: browser_errors.append(message.text)
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: browser_errors.append(str(error)))
                page.on(
                    "response",
                    lambda response: http_errors.append(
                        f"HTTP {response.status} {response.url}"
                    )
                    if response.status >= 400
                    else None,
                )
                page.set_default_timeout(20_000)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(video_path))
                page.wait_for_function(
                    "() => { const video = document.querySelector('#video'); "
                    "return video && video.readyState >= 2 && video.videoWidth > 0; }",
                    timeout=30_000,
                )
                page.locator("#subtitleFile").set_input_files(str(subtitles_path))
                page.wait_for_function(
                    "() => document.querySelectorAll('#segments .segment').length === 8"
                )

                page.locator("#retimeCueA").select_option("1")
                page.locator("#retimeCueB").select_option("6")
                page.locator("#retimeTargetA").fill(str(TARGET_A))
                page.locator("#retimeTargetB").fill(str(TARGET_B))
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& document.querySelectorAll('#retimeComparison tbody tr').length === 8 "
                    "&& !document.querySelector('#retimeApply').disabled"
                )
                page.screenshot(path=str(screenshot_path), full_page=True)

                page.locator("#retimeApply").click()
                page.wait_for_function(
                    "() => document.querySelectorAll('#segments .segment').length === 8 "
                    "&& !document.querySelector('#exportSrt').disabled"
                )
                applied_rows = page.locator("#segments .segment").all()
                require(len(applied_rows) == len(expected), "Web apply changed the cue count.")
                for index, (row, wanted) in enumerate(
                    zip(applied_rows, expected, strict=True), 1
                ):
                    times = row.locator("input[type='number']").all()
                    found_start, found_end = float(times[0].input_value()), float(
                        times[1].input_value()
                    )
                    require(
                        math.isclose(found_start, wanted.start, abs_tol=0.0051)
                        and math.isclose(found_end, wanted.end, abs_tol=0.0051),
                        f"Web apply cue {index} time mismatch: "
                        f"{found_start:.2f}–{found_end:.2f}.",
                    )
                    require(
                        row.locator("textarea").input_value() == wanted.text,
                        f"Web apply cue {index} changed subtitle text.",
                    )

                page.locator("#subtitleExportFormat").select_option("srt")
                srt_download = save_download(page, "#exportSrt", downloads)
                verify_cues(
                    srt_download,
                    read_subtitles(srt_download),
                    expected,
                    label="Web SRT readback",
                )
                page.locator("#subtitleExportFormat").select_option("vtt")
                vtt_download = save_download(page, "#exportSrt", downloads)
                verify_cues(
                    vtt_download,
                    read_subtitles(vtt_download),
                    expected,
                    label="Web VTT readback",
                )

                page.locator("#retimeUndo").click()
                page.wait_for_function(
                    "() => document.querySelectorAll('#segments .segment').length === 8 "
                    "&& Number(document.querySelector('#segments .segment input[type=number]').value) === 5"
                )
                restored_rows = page.locator("#segments .segment").all()
                source_cues = read_srt(subtitles_path)
                require(len(restored_rows) == len(source_cues), "Web undo changed the cue count.")
                for index, (row, wanted) in enumerate(
                    zip(restored_rows, source_cues, strict=True), 1
                ):
                    times = row.locator("input[type='number']").all()
                    require(
                        float(times[0].input_value()) == wanted.start
                        and float(times[1].input_value()) == wanted.end,
                        f"Web undo did not restore cue {index} timestamps.",
                    )
                    require(
                        row.locator("textarea").input_value() == wanted.text,
                        f"Web undo did not restore cue {index} text.",
                    )
                require(page.locator("#retimeUndo").is_hidden(), "Web undo control remained visible.")
                require(not http_errors, f"Web requests returned HTTP errors: {http_errors}")
                require(not browser_errors, f"Browser console/page errors: {browser_errors}")
            finally:
                browser.close()
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=10)
        server_log.close()

    return {
        "base_url": base_url,
        "preview_screenshot": str(screenshot_path),
        "downloads": {
            "srt": str(srt_download),
            "vtt": str(vtt_download),
        },
        "server_log": str(server_log_path),
        "workspace": str(workspace),
        "browser_errors": browser_errors,
        "http_errors": http_errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        required=True,
        help="保存样例、导出文件、日志、截图与报告的目录",
    )
    parser.add_argument(
        "--bootstrap",
        action="store_true",
        help="将 Playwright 指向用户缓存中的预装浏览器，不会下载浏览器",
    )
    args = parser.parse_args()

    global ARTIFACT_DIR, COMMAND_LOG
    ARTIFACT_DIR = args.artifacts_dir.expanduser().resolve()
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    COMMAND_LOG = ARTIFACT_DIR / "command-logs.jsonl"
    COMMAND_LOG.write_text("", encoding="utf-8")
    report_path = ARTIFACT_DIR / "report.json"
    report: dict[str, Any] = {
        "status": "running",
        "artifacts_dir": str(ARTIFACT_DIR),
        "anchors": {
            "source_a": SOURCE_A,
            "target_a": TARGET_A,
            "source_b": SOURCE_B,
            "target_b": TARGET_B,
            "source_30_mapped_to": TARGET_A
            + (30 - SOURCE_A) * (TARGET_B - TARGET_A) / (SOURCE_B - SOURCE_A),
        },
    }
    try:
        for binary in ("ffmpeg", "ffprobe"):
            require(shutil.which(binary) is not None, f"{binary} is required on PATH.")
        prepare_playwright(bootstrap=args.bootstrap)

        sample_directory = ARTIFACT_DIR / "generated-sample"
        sample_directory.mkdir(exist_ok=True)
        run(
            [
                sys.executable,
                str(PROJECT_ROOT / "examples" / "two_point_retiming" / "generate_sample.py"),
                "--output-dir",
                str(sample_directory),
            ],
            timeout=300,
            label="generate-sample-video",
        )
        short_video = sample_directory / "原创夜航短片.mp4"
        video_path = ARTIFACT_DIR / "two-anchor-sync-90s.mp4"
        run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-stream_loop",
                "-1",
                "-i",
                str(short_video),
                "-f",
                "lavfi",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-t",
                str(VIDEO_DURATION),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "27",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                "-movflags",
                "+faststart",
                str(video_path),
            ],
            timeout=600,
            label="extend-sample-video",
        )

        subtitles_path = ARTIFACT_DIR / "two-anchor-input.srt"
        subtitles_path.write_text(FIXTURE_TEXT, encoding="utf-8")
        source_cues = read_srt(subtitles_path)
        require(len(source_cues) == 8, "The generated SRT fixture must contain eight cues.")
        require(source_cues[1].start == SOURCE_A, "First source anchor must be at 10 seconds.")
        require(source_cues[6].start == SOURCE_B, "Second source anchor must be at 70 seconds.")
        expected = expected_retimed(source_cues)
        require(
            math.isclose(expected[3].start, 33.0, rel_tol=0, abs_tol=1e-9),
            "The 30-second cue must map to 33 seconds.",
        )
        original_hashes = {
            str(path): sha256(path) for path in (subtitles_path, short_video, video_path)
        }

        cli_srt = ARTIFACT_DIR / "retimed-cli.srt"
        cli_vtt = ARTIFACT_DIR / "retimed-cli.vtt"
        cli = [sys.executable, "-m", "captioncut"]
        for output in (cli_srt, cli_vtt):
            run(
                [
                    *cli,
                    "retime",
                    str(subtitles_path),
                    "--source-a",
                    str(SOURCE_A),
                    "--target-a",
                    str(TARGET_A),
                    "--source-b",
                    str(SOURCE_B),
                    "--target-b",
                    str(TARGET_B),
                    "--output",
                    str(output),
                ],
                label=f"cli-retime-{output.suffix[1:]}",
            )
            verify_cues(
                output,
                read_subtitles(output),
                expected,
                label=f"CLI {output.suffix[1:].upper()} readback",
            )

        shifted_path = ARTIFACT_DIR / "shifted-cli.srt"
        run(
            [
                *cli,
                "shift-subtitles",
                str(subtitles_path),
                str(shifted_path),
                "--offset",
                str(SHIFT),
            ],
            label="cli-whole-track-shift",
        )
        verify_cues(
            shifted_path,
            read_subtitles(shifted_path),
            expected_shifted(source_cues),
            label="CLI whole-track shift readback",
        )

        web_results = check_web(
            video_path=video_path,
            subtitles_path=subtitles_path,
            expected=expected,
        )
        changed_inputs = [
            path
            for path, original_hash in original_hashes.items()
            if sha256(Path(path)) != original_hash
        ]
        require(not changed_inputs, f"Source files were modified: {changed_inputs}")

        report.update(
            {
                "status": "passed",
                "source_hashes": original_hashes,
                "source_files_unchanged": True,
                "cue_count": len(source_cues),
                "multiline_cue_index": next(
                    index for index, cue in enumerate(source_cues, 1) if "\n" in cue.text
                ),
                "cli_outputs": {
                    "retimed_srt": str(cli_srt),
                    "retimed_vtt": str(cli_vtt),
                    "shifted_srt": str(shifted_path),
                },
                "web": web_results,
                "command_log": str(COMMAND_LOG),
            }
        )
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Two-anchor synchronization smoke passed. Report: {report_path}")
        print(f"Preview screenshot: {web_results['preview_screenshot']}")
        print(f"Web downloads: {web_results['downloads']['srt']} and {web_results['downloads']['vtt']}")
        print(f"Source files unchanged: {len(original_hashes)} SHA-256 checks passed.")
        return 0
    except Exception as error:
        report.update(
            {
                "status": "failed",
                "error": str(error),
                "command_log": str(COMMAND_LOG),
            }
        )
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Two-anchor synchronization smoke failed. Report: {report_path}", file=sys.stderr)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
