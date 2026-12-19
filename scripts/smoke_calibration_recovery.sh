#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
WORK_DIR="${CAPTIONCUT_SMOKE_ARTIFACT_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/captioncut-calibration-smoke.XXXXXX")}"
mkdir -p "$WORK_DIR"
WORK_DIR="$(cd -- "$WORK_DIR" && pwd)"
exec > >(tee "$WORK_DIR/playwright-download-smoke.log") 2>&1
printf 'Evidence directory: <ARTIFACT_DIR>\n'

report_exit_status() {
    status=$?
    trap - EXIT
    printf '%s\n' "$status" > "$WORK_DIR/exit-code.txt" || true
    printf 'Smoke script exit status: %s\n' "$status"
    exit "$status"
}
trap report_exit_status EXIT

export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

python - "$ROOT" "$WORK_DIR" <<'PY'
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

from captioncut.subtitles import read_srt, read_vtt


root = Path(sys.argv[1])
work_dir = Path(sys.argv[2])


def redact(value: object) -> str:
    text = str(value)
    return text.replace(str(work_dir), "<ARTIFACT_DIR>").replace(str(root), "<REPO_ROOT>")


head_sha_at_smoke = subprocess.run(
    ["git", "rev-parse", "HEAD"],
    cwd=root,
    check=True,
    capture_output=True,
    text=True,
).stdout.strip()
video_path = work_dir / "原创夜航短片.mp4"
subtitle_path = work_dir / "人为漂移字幕.srt"
expected_texts = [
    "夜航者离开蓝色星港。",
    "远处的金色信标开始闪烁。",
    "飞船穿过一片安静的星云。",
    "航线尽头出现新的光点。",
    "引擎声渐渐融进宇宙的寂静。",
    "旅程在晨光抵达前继续。",
    "星港已经成为身后的微光。",
]
expected_starts = [1.2, 3.0, 6.6, 9.0, 12.6, 15.0, 19.8]
expected_ends = [2.4, 4.2, 7.8, 10.2, 13.8, 16.2, 21.0]
expected_ranges = [
    "1.20–2.40 秒",
    "3.00–4.20 秒",
    "6.60–7.80 秒",
    "9.00–10.20 秒",
    "12.60–13.80 秒",
    "15.00–16.20 秒",
    "19.80–21.00 秒",
]

subprocess.run(
    [
        sys.executable,
        str(root / "examples" / "two_point_retiming" / "generate_sample.py"),
        "--output-dir",
        str(work_dir),
    ],
    check=True,
    capture_output=True,
    text=True,
)

cli_retimed_path = work_dir / "命令行双锚点校正.srt"
cli_command_display = (
    "python -m captioncut retime <ARTIFACT_DIR>/人为漂移字幕.srt "
    "--output <ARTIFACT_DIR>/命令行双锚点校正.srt "
    "--source-a 2 --target-a 3 --source-b 12 --target-b 15"
)
cli_retime = subprocess.run(
    [
        sys.executable,
        "-m",
        "captioncut",
        "retime",
        str(subtitle_path),
        "--output",
        str(cli_retimed_path),
        "--source-a",
        "2",
        "--target-a",
        "3",
        "--source-b",
        "12",
        "--target-b",
        "15",
    ],
    cwd=root,
    check=False,
    capture_output=True,
    text=True,
)
cli_retime_log_path = work_dir / "cli-retime.log"
cli_retime_log_path.write_text(
    "\n".join(
        [
            f"$ {cli_command_display}",
            "--- stdout ---",
            redact(cli_retime.stdout),
            "--- stderr ---",
            redact(cli_retime.stderr),
            "--- exit code ---",
            str(cli_retime.returncode),
            "",
        ]
    ),
    encoding="utf-8",
)
print(f"CLI command: {cli_command_display}")
print("CLI stdout:")
print(redact(cli_retime.stdout), end="" if cli_retime.stdout.endswith("\n") else "\n")
print("CLI stderr:")
print(redact(cli_retime.stderr), end="" if cli_retime.stderr.endswith("\n") else "\n")
print(f"CLI exit code: {cli_retime.returncode}")
print(f"CLI output log: {cli_retime_log_path.name}")
if cli_retime.returncode != 0:
    raise subprocess.CalledProcessError(
        cli_retime.returncode,
        cli_retime.args,
        output=cli_retime.stdout,
        stderr=cli_retime.stderr,
    )
cli_cues = read_srt(cli_retimed_path)
assert [cue.text for cue in cli_cues] == expected_texts
assert [round(cue.start, 2) for cue in cli_cues] == expected_starts
assert [round(cue.end, 2) for cue in cli_cues] == expected_ends

video_with_audio_path = work_dir / "原创夜航短片-含音轨.mp4"
subprocess.run(
    [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-shortest",
        str(video_with_audio_path),
    ],
    check=True,
)
video_with_audio_path.replace(video_path)

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

base_url = f"http://127.0.0.1:{port}"
server_log_path = work_dir / "server.log"
server_env = {**os.environ, "PYTHONPATH": str(root / "src")}
with server_log_path.open("w", encoding="utf-8") as server_log:
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "captioncut",
            "serve",
            "--port",
            str(port),
            "--workspace",
            str(work_dir),
        ],
        cwd=work_dir,
        env=server_env,
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            if server.poll() is not None:
                raise RuntimeError(f"CaptionCut 服务退出，日志：\n{redact(server_log_path.read_text(encoding='utf-8'))}")
            try:
                with urllib.request.urlopen(base_url, timeout=1) as response:
                    assert b"CaptionCut" in response.read()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        f"CaptionCut 服务启动超时，日志：\n{redact(server_log_path.read_text(encoding='utf-8'))}"
                    )
                time.sleep(0.05)

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                browser_issues = {
                    "console_errors": [],
                    "page_errors": [],
                    "http_errors": [],
                }
                page.on(
                    "console",
                    lambda message: browser_issues["console_errors"].append(message.text)
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: browser_issues["page_errors"].append(str(error)))
                page.on(
                    "response",
                    lambda response: browser_issues["http_errors"].append(
                        {
                            "status": response.status,
                            "url": response.url,
                            "method": response.request.method,
                        }
                    )
                    if response.status >= 400
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(video_path))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#subtitleFile").set_input_files(str(subtitle_path))
                page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 7")

                for selector, dialogue in (
                    ("#retimeCueA", expected_texts[1]),
                    ("#retimeCueB", expected_texts[5]),
                ):
                    option = page.locator(f"{selector} option").filter(has_text=dialogue).first
                    page.locator(selector).select_option(option.get_attribute("value"))
                page.locator("#retimeTargetA").fill("3")
                page.locator("#retimeTargetB").fill("15")

                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& document.querySelectorAll('#retimeComparison tbody tr').length === 7"
                )
                rows = page.locator("#retimeComparison tbody tr")
                preview_ranges = [row.locator("td").nth(2).inner_text() for row in rows.all()]
                preview_texts = [row.locator("td").nth(3).inner_text() for row in rows.all()]
                assert preview_ranges == expected_ranges, preview_ranges
                assert preview_texts == expected_texts, preview_texts
                assert page.locator("#retimeApply").is_enabled()
                assert page.locator("#exportSrt").is_disabled()
                assert page.locator("#exportVideo").is_disabled()
                before_screenshot_path = work_dir / "calibration-before.png"
                page.locator(".retime-workspace").screenshot(path=str(before_screenshot_path))

                video = page.locator("#video")
                for anchor_time, anchor_text in ((3.1, expected_texts[1]), (15.1, expected_texts[5])):
                    video.evaluate("(element, time) => { element.currentTime = time; }", anchor_time)
                    page.wait_for_function(
                        "([time, text]) => Math.abs(document.querySelector('#video').currentTime - time) < 0.25 "
                        "&& document.querySelector('#captionPreview').textContent === text",
                        arg=[anchor_time, anchor_text],
                    )
                    assert page.locator("#captionPreview").inner_text() == anchor_text

                page.locator("#retimeApply").click()
                page.wait_for_function("() => !document.querySelector('#exportSrt').disabled")
                segment_rows = page.locator("#segments .segment")
                applied_starts = [
                    float(row.locator('input[type="number"]').first.input_value())
                    for row in segment_rows.all()
                ]
                assert applied_starts == expected_starts, applied_starts
                assert [
                    row.locator("textarea").input_value() for row in segment_rows.all()
                ] == expected_texts
                after_screenshot_path = work_dir / "calibration-after.png"
                page.locator(".retime-workspace").screenshot(path=str(after_screenshot_path))

                video_url = video.get_attribute("src")
                video.evaluate("element => { element.currentTime = 9.1; }")
                page.wait_for_function(
                    "() => document.querySelector('#captionPreview').textContent "
                    f"=== {expected_texts[3]!r}"
                )
                assert video.get_attribute("src") == video_url
                playback_time = float(video.evaluate("element => element.currentTime"))
                assert abs(playback_time - 9.1) < 0.25, playback_time

                with page.expect_download() as srt_download_info:
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/subtitles/export")
                    ) as exported:
                        page.locator("#exportSrt").click()
                result = exported.value.json()
                srt_download = srt_download_info.value
                exported_path = work_dir / srt_download.suggested_filename
                srt_download.save_as(exported_path)
                assert exported_path.suffix.lower() == ".srt", exported_path
                assert exported_path.name == result["name"], result
                with urllib.request.urlopen(base_url + result["url"]) as response:
                    srt_response_bytes = response.read()
                assert exported_path.read_bytes() == srt_response_bytes

                cues = read_srt(exported_path)
                assert [cue.text for cue in cues] == expected_texts
                assert [round(cue.start, 2) for cue in cues] == expected_starts
                assert [round(cue.end, 2) for cue in cues] == expected_ends

                page.locator("#subtitleExportFormat").select_option("vtt")
                assert page.locator("#exportSrt").is_enabled()
                with page.expect_download() as vtt_download_info:
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/subtitles/export")
                    ) as vtt_export_response:
                        page.locator("#exportSrt").click()
                vtt_result = vtt_export_response.value.json()
                assert vtt_result["format"] == "vtt", vtt_result
                vtt_download = vtt_download_info.value
                vtt_path = work_dir / vtt_download.suggested_filename
                vtt_download.save_as(vtt_path)
                assert vtt_path.suffix.lower() == ".vtt", vtt_path
                assert vtt_path.name == vtt_result["name"], vtt_result
                with urllib.request.urlopen(base_url + vtt_result["url"]) as response:
                    vtt_response_bytes = response.read()
                assert vtt_path.read_bytes() == vtt_response_bytes
                vtt_cues = read_vtt(vtt_path)
                assert [cue.text for cue in vtt_cues] == expected_texts
                assert [round(cue.start, 2) for cue in vtt_cues] == expected_starts
                assert [round(cue.end, 2) for cue in vtt_cues] == expected_ends

                report_path = work_dir / "calibration-verification.json"
                report_path.write_text(
                    json.dumps(
                        {
                            "head_sha_at_smoke": head_sha_at_smoke,
                            "playwright_smoke_log": "playwright-download-smoke.log",
                            "preview": [
                                {"text": text, "displayed_range": actual_range}
                                for text, actual_range in zip(preview_texts, preview_ranges, strict=True)
                            ],
                            "playback": {
                                "requested_video_time_seconds": 9.1,
                                "actual_video_time_seconds": playback_time,
                                "visible_caption": expected_texts[3],
                            },
                            "cli_retime": {
                                "command": cli_command_display,
                                "stdout": redact(cli_retime.stdout),
                                "stderr": redact(cli_retime.stderr),
                                "exit_code": cli_retime.returncode,
                                "log": cli_retime_log_path.name,
                                "file": cli_retimed_path.name,
                                "source_anchors_seconds": [2, 12],
                                "target_anchors_seconds": [3, 15],
                                "cues": [
                                    {
                                        "text": cue.text,
                                        "actual_start_seconds": round(cue.start, 2),
                                        "expected_start_seconds": expected_start,
                                        "actual_end_seconds": round(cue.end, 2),
                                        "expected_end_seconds": expected_end,
                                    }
                                    for cue, expected_start, expected_end in zip(
                                        cli_cues, expected_starts, expected_ends, strict=True
                                    )
                                ],
                            },
                            "browser_issues": browser_issues,
                            "export": {
                                "file": exported_path.name,
                                "browser_download_matches_download_endpoint": (
                                    exported_path.read_bytes() == srt_response_bytes
                                ),
                                "cues": [
                                    {
                                        "text": cue.text,
                                        "actual_start_seconds": round(cue.start, 2),
                                        "expected_start_seconds": expected_start,
                                        "actual_end_seconds": round(cue.end, 2),
                                        "expected_end_seconds": expected_end,
                                    }
                                    for cue, expected_start, expected_end in zip(
                                        cues, expected_starts, expected_ends, strict=True
                                    )
                                ],
                            },
                            "vtt_export": {
                                "file": vtt_path.name,
                                "api_format": vtt_result["format"],
                                "browser_download_matches_download_endpoint": (
                                    vtt_path.read_bytes() == vtt_response_bytes
                                ),
                                "cues": [
                                    {
                                        "text": cue.text,
                                        "actual_start_seconds": round(cue.start, 2),
                                        "expected_start_seconds": expected_start,
                                        "actual_end_seconds": round(cue.end, 2),
                                        "expected_end_seconds": expected_end,
                                    }
                                    for cue, expected_start, expected_end in zip(
                                        vtt_cues, expected_starts, expected_ends, strict=True
                                    )
                                ],
                            },
                            "before_screenshot": before_screenshot_path.name,
                            "after_screenshot": after_screenshot_path.name,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                print("Evidence directory: <ARTIFACT_DIR>")
                print(f"Fixture video: {video_path.name}")
                print(f"Drifted subtitle fixture: {subtitle_path.name}")
                print(f"Before screenshot: {before_screenshot_path.name}")
                print(f"After screenshot: {after_screenshot_path.name}")
                print(f"Preview/export verification: {report_path.name}")
                print(f"CLI two-anchor SRT: {cli_retimed_path.name}")
                print(f"Exported SRT: {exported_path.name}")
                print(f"Downloaded and parsed WebVTT: {vtt_path.name}")
                print(f"Server log: {server_log_path.name}")
                print(f"Browser health: {json.dumps(browser_issues, ensure_ascii=False)}")
                print("Exported SRT timestamps and cue text:")
                print(exported_path.read_text(encoding="utf-8").rstrip())
                print("Downloaded WebVTT timestamps and cue text:")
                print(vtt_path.read_text(encoding="utf-8").rstrip())
                print("Preview/export time reconciliation:")
                for index, (cue, expected_start, expected_end) in enumerate(
                    zip(cues, expected_starts, expected_ends, strict=True)
                ):
                    print(
                        f"{cue.text}: preview={expected_ranges[index]}, "
                        f"export={cue.start:.2f}–{cue.end:.2f}s, "
                        f"expected={expected_start:.2f}–{expected_end:.2f}s"
                    )
                assert not browser_issues["console_errors"], browser_issues
                assert not browser_issues["page_errors"], browser_issues
                assert not browser_issues["http_errors"], browser_issues
                print(
                    "Calibration smoke passed: CLI and browser two-anchor calibration, preview, playback, "
                    "SRT/VTT export readback, and browser health match."
                )
            finally:
                browser.close()
    except BaseException:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
        raise
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
PY
