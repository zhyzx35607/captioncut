#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TEMP_BASE="$(cd -- "${TMPDIR:-/tmp}" && pwd)"
RUN_DIR="$(mktemp -d "$TEMP_BASE/captioncut-first-export.XXXXXX")"
BROWSER_CACHE="${PLAYWRIGHT_BROWSERS_PATH:-${XDG_CACHE_HOME:-$HOME/.cache}/ms-playwright}"
WORK_DIR="${CAPTIONCUT_SMOKE_ARTIFACT_DIR:-$RUN_DIR/evidence}"
mkdir -p "$WORK_DIR"
WORK_DIR="$(cd -- "$WORK_DIR" && pwd)"
case "$WORK_DIR/" in
    "$TEMP_BASE/"*) ;;
    *) printf 'CAPTIONCUT_SMOKE_ARTIFACT_DIR must be inside TMPDIR (%s).\n' "$TEMP_BASE" >&2; exit 1 ;;
esac
printf 'Evidence directory: %s\n' "$WORK_DIR"

report_exit_status() {
    status=$?
    trap - EXIT
    printf '%s\n' "$status" > "$WORK_DIR/exit-code.txt" || true
    printf 'Smoke script exit status: %s\nEvidence directory: %s\n' "$status" "$WORK_DIR"
    exit "$status"
}
trap report_exit_status EXIT

for executable in python3 ffmpeg ffprobe fc-match; do
    command -v "$executable" >/dev/null || { printf 'Missing prerequisite: %s\n' "$executable" >&2; exit 1; }
done

PLAYWRIGHT_VERSION="$(python3 -c 'from importlib.metadata import version; print(version("playwright"))' 2>/dev/null || true)"
export TMPDIR="$RUN_DIR/tmp" TMP="$RUN_DIR/tmp" TEMP="$RUN_DIR/tmp"
export PIP_CACHE_DIR="$RUN_DIR/pip-cache" UV_CACHE_DIR="$RUN_DIR/uv-cache"
export XDG_CACHE_HOME="$RUN_DIR/cache" PYTHONPYCACHEPREFIX="$RUN_DIR/pycache"
export PLAYWRIGHT_BROWSERS_PATH="$BROWSER_CACHE" PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUNBUFFERED=1
unset PYTHONPATH PYTHONHOME
mkdir -p "$TMPDIR" "$PIP_CACHE_DIR" "$UV_CACHE_DIR" "$XDG_CACHE_HOME" "$RUN_DIR/app"

printf 'Installing with the README virtual-environment workflow (log: %s/install.log).\n' "$WORK_DIR"
{
    python3 -m venv "$RUN_DIR/venv"
    source "$RUN_DIR/venv/bin/activate"
    python -m pip install --upgrade pip
    (cd -- "$ROOT" && python -m pip install .)
    python -m pip install "playwright${PLAYWRIGHT_VERSION:+==$PLAYWRIGHT_VERSION}"
    python -m pip freeze
} > "$WORK_DIR/install.log" 2>&1 || { cat "$WORK_DIR/install.log" >&2; exit 1; }

cd -- "$RUN_DIR/app"
python - "$ROOT" "$WORK_DIR" <<'PY' 2>&1 | tee "$WORK_DIR/smoke.log"
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from importlib.metadata import version
from pathlib import Path

import captioncut
from playwright.sync_api import sync_playwright


root = Path(sys.argv[1]).resolve()
work_dir = Path(sys.argv[2]).resolve()
app_dir = Path.cwd()
edited_text = "首次导出成功，字幕已修改。"
report = {
    "status": "running",
    "installed_package": str(Path(captioncut.__file__).resolve()),
    "python": sys.version,
    "playwright_version": version("playwright"),
    "browser_issues": {"console_errors": [], "page_errors": [], "http_errors": []},
}
page = None
browser = None
server = None


def write_json(name, data):
    (work_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_command(command):
    result = subprocess.run(command, capture_output=True, check=False)
    with (work_dir / "media-verification.log").open("a", encoding="utf-8") as log:
        log.write("$ " + " ".join(str(argument) for argument in command) + "\n")
        log.write(result.stderr.decode("utf-8", errors="replace"))
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {command!r}\n{result.stderr.decode(errors='replace')}")
    return result.stdout


def probe(path, name):
    metadata = json.loads(run_command([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path),
    ]))
    write_json(name, metadata)
    return metadata


def extract_frame(path, timestamp, output, subtitle_file=None):
    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-threads", "2",
        "-filter_threads", "1", "-filter_complex_threads", "1", "-i", str(path),
        "-ss", f"{timestamp:.6f}",
    ]
    if subtitle_file is not None:
        command.extend(["-vf", f"subtitles={subtitle_file.name}"])
    command.extend(["-frames:v", "1", "-threads", "1", str(output)])
    run_command(command)
    return run_command([
        "ffmpeg", "-v", "error", "-threads", "1", "-i", str(output),
        "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ])


def reference_subtitle(path, text, width, height, style):
    def ass_color(value):
        return f"&H00{value[5:7]}{value[3:5]}{value[1:3]}"

    horizontal = round(width * style["position_x"] / 100)
    vertical = round(height * style["position_y"] / 100)
    contents = "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Expected,{style['font_family']},{style['font_size']},{ass_color(style['color'])},&H000000FF,{ass_color(style['outline_color'])},&HFF000000,-1,0,0,0,100,100,0,0,1,{style['outline_width']},0,5,24,24,24,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        f"Dialogue: 0,0:00:00.00,0:00:30.00,Expected,,0,0,0,,{{\\an5\\pos({horizontal},{vertical})}}{text}",
        "",
    ])
    path.write_text(contents, encoding="utf-8")


def glyph_mask(frame, source):
    pixels = set()
    for offset in range(0, len(frame), 3):
        color = frame[offset:offset + 3]
        if min(color) >= 180 and max(color) - min(color) <= 55 and min(color) - max(source[offset:offset + 3]) >= 70:
            pixels.add(offset // 3)
    return pixels


def mask_iou(first, second):
    union = first | second
    return len(first & second) / len(union) if union else 0


def verify_media(source_path, output_path, export_options, cue):
    source_metadata = probe(source_path, "source.ffprobe.json")
    output_metadata = probe(output_path, "export.ffprobe.json")
    source_video = next(stream for stream in source_metadata["streams"] if stream["codec_type"] == "video")
    video_streams = [stream for stream in output_metadata["streams"] if stream["codec_type"] == "video"]
    audio_streams = [stream for stream in output_metadata["streams"] if stream["codec_type"] == "audio"]
    assert video_streams and audio_streams, "Downloaded MP4 must contain both video and audio streams"
    assert video_streams[0]["codec_name"] == "h264", video_streams
    assert audio_streams[0]["codec_name"] == "aac", audio_streams
    width = int(source_video["width"])
    height = int(source_video["height"])
    assert (video_streams[0]["width"], video_streams[0]["height"]) == (width, height)
    source_duration = float(source_metadata["format"]["duration"])
    output_duration = float(output_metadata["format"]["duration"])
    assert abs(source_duration - 8) <= 0.25, source_duration
    clip_start = float(export_options.get("start") or 0)
    clip_end = float(export_options.get("end") or source_duration)
    assert abs(clip_start) <= 0.05 and abs(clip_end - source_duration) <= 0.1, export_options
    assert abs(output_duration - (clip_end - clip_start)) <= 0.25, output_duration
    run_command([
        "ffmpeg", "-v", "error", "-xerror", "-threads", "2", "-i", str(output_path),
        "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
    ])

    style = export_options["style"]
    assert style["color"].upper() == "#FFFFFF" and not style["background_opacity"], style
    assert float(export_options.get("offset") or 0) == 0, export_options
    assert len(edited_text) * style["font_size"] < width * 0.9
    font_match = run_command(["fc-match", "-f", "%{family}\n", style["font_family"] + ":lang=zh-cn"]).decode().strip()
    assert "CJK" in font_match or "Chinese" in font_match, f"Chinese font is unavailable: {font_match}"
    timestamp = (float(cue["start"]) + float(cue["end"])) / 2
    assert clip_start < timestamp < clip_end
    source_pixels = extract_frame(source_path, timestamp, work_dir / "source-frame.png")
    actual_pixels = extract_frame(output_path, timestamp - clip_start, work_dir / "export-edited-cue.png")
    expected_ass = app_dir / "expected-edited.ass"
    reference_subtitle(expected_ass, edited_text, width, height, style)
    expected_pixels = extract_frame(source_path, timestamp, work_dir / "expected-edited-cue.png", expected_ass)
    (work_dir / expected_ass.name).write_text(expected_ass.read_text(encoding="utf-8"), encoding="utf-8")
    assert len(source_pixels) == len(actual_pixels) == len(expected_pixels) == width * height * 3
    actual_mask = glyph_mask(actual_pixels, source_pixels)
    expected_mask = glyph_mask(expected_pixels, source_pixels)
    similarity = mask_iou(actual_mask, expected_mask)
    pixel_report = {
        "edited_text": edited_text,
        "source_time_seconds": timestamp,
        "export_time_seconds": timestamp - clip_start,
        "font_match": font_match,
        "actual_glyph_pixels": len(actual_mask),
        "expected_glyph_pixels": len(expected_mask),
        "glyph_mask_iou": similarity,
        "minimum_glyph_pixels": 500,
        "minimum_glyph_mask_iou": 0.72,
        "comparison": "Independent ASS rendering of the edited Chinese text, compared against bright glyph pixels absent from the source frame",
    }
    write_json("pixel-verification.json", pixel_report)
    mask_bytes = bytearray(width * height * 3)
    overlap = actual_mask & expected_mask
    for pixel in actual_mask | expected_mask:
        start = pixel * 3
        mask_bytes[start:start + 3] = bytes((0, 220, 0) if pixel in overlap else (255, 0, 0))
    mask_file = app_dir / "glyph-comparison.ppm"
    mask_file.write_bytes(f"P6\n{width} {height}\n255\n".encode() + mask_bytes)
    run_command(["ffmpeg", "-y", "-v", "error", "-i", str(mask_file), "-threads", "1", str(work_dir / "glyph-comparison.png")])
    assert len(actual_mask) >= 500 and len(expected_mask) >= 500, pixel_report
    assert similarity >= 0.72, f"Exported glyphs do not match the edited Chinese text: {pixel_report}"
    return {"duration_seconds": output_duration, "width": width, "height": height, "pixel_verification": pixel_report}


try:
    assert root not in Path(captioncut.__file__).resolve().parents, "Smoke must import the installed wheel, not src"
    report["ffmpeg_version"] = run_command(["ffmpeg", "-version"]).decode().splitlines()[0]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    report["base_url"] = base_url
    with (work_dir / "server.log").open("w", encoding="utf-8") as server_log:
        server = subprocess.Popen(
            [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(app_dir / "workspace")],
            cwd=app_dir,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 30
        while True:
            if server.poll() is not None:
                raise RuntimeError("Installed CaptionCut server exited; see server.log")
            try:
                with urllib.request.urlopen(base_url, timeout=1) as response:
                    assert b"CaptionCut" in response.read()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Installed CaptionCut server did not start; see server.log")
                time.sleep(0.1)

        with sync_playwright() as playwright:
            executable_path = Path(playwright.chromium.executable_path)
            launch_options = {"headless": True}
            if not executable_path.is_file():
                cache = Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
                candidates = sorted(cache.glob("chromium-*/chrome-linux*/chrome"))
                if not candidates:
                    candidates = sorted(cache.glob("chromium_headless_shell-*/chrome-linux*/headless_shell"))
                if not candidates:
                    raise RuntimeError(f"No cached Chromium executable in {cache}; provision the browser cache before running this smoke")
                launch_options["executable_path"] = str(candidates[-1])
            browser = playwright.chromium.launch(**launch_options)
            report["browser_version"] = browser.version
            context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 1100})
            context.tracing.start(screenshots=True, snapshots=True, sources=True)
            page = context.new_page()
            page.set_default_timeout(30_000)
            issues = report["browser_issues"]
            page.on("console", lambda message: issues["console_errors"].append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: issues["page_errors"].append(str(error)))
            page.on("response", lambda response: issues["http_errors"].append({
                "status": response.status, "url": response.url, "method": response.request.method,
            }) if response.status >= 400 else None)
            downloads = []
            page.on("download", lambda download: downloads.append(download))
            try:
                print("Opening the installed application and choosing its real demo entry…")
                page.goto(base_url, wait_until="networkidle")
                page.screenshot(path=str(work_dir / "01-first-open.png"), full_page=True)
                page.get_by_role("button", name=re.compile("体验示例")).click()
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2 && document.querySelectorAll('#segments .segment').length === 4")
                rows = page.locator("#segments .segment")
                original_cues = [{
                    "start": float(row.locator('input[type="number"]').nth(0).input_value()),
                    "end": float(row.locator('input[type="number"]').nth(1).input_value()),
                    "text": row.locator("textarea").input_value(),
                } for row in rows.all()]
                assert all(re.search("[\\u4e00-\\u9fff]", cue["text"]) for cue in original_cues), original_cues
                report["original_cues"] = original_cues
                source_url = page.locator("#video").evaluate("element => element.currentSrc")
                source_response = context.request.get(source_url)
                assert source_response.ok, f"Demo media request failed: {source_response.status}"
                source_path = work_dir / "demo-source.mp4"
                source_path.write_bytes(source_response.body())
                assert source_path.stat().st_size > 10_000
                rows.first.locator("textarea").fill(edited_text)
                rows.first.locator("textarea").press("Tab")
                cue = original_cues[0]
                preview_time = (cue["start"] + cue["end"]) / 2
                page.locator("#video").evaluate("(element, seconds) => { element.pause(); element.currentTime = seconds; }", preview_time)
                page.wait_for_function("text => document.querySelector('#captionPreview').textContent === text", arg=edited_text)
                page.screenshot(path=str(work_dir / "02-edited-chinese-preview.png"), full_page=True)
                print("Exporting the edited Chinese cue and saving the browser download…")
                with page.expect_response(lambda response: urllib.parse.urlparse(response.url).path == "/api/video/export", timeout=180_000) as exported:
                    page.locator("#exportVideo").click()
                export_response = exported.value
                export_options = export_response.request.post_data_json
                write_json("export-request.json", export_options)
                assert export_response.ok, f"Video export failed: {export_response.status} {export_response.text()}"
                result = export_response.json()
                write_json("export-response.json", result)
                assert export_options["segments"][0]["text"] == edited_text, export_options
                link_clicked = False
                download_deadline = time.monotonic() + 30
                while not downloads:
                    if not link_clicked:
                        for link in page.locator("a[href]").all():
                            href = link.get_attribute("href")
                            if urllib.parse.urljoin(base_url, href) == urllib.parse.urljoin(base_url, result["url"]) and link.is_visible():
                                link.click()
                                link_clicked = True
                                break
                    if time.monotonic() >= download_deadline:
                        raise RuntimeError("Export succeeded but no browser download or visible completion download link appeared")
                    page.wait_for_timeout(100)
                download = downloads[0]
                assert download.failure() is None, download.failure()
                assert download.suggested_filename.lower().endswith(".mp4"), download.suggested_filename
                output_path = work_dir / "first-export.mp4"
                download.save_as(output_path)
                assert output_path.stat().st_size > 10_000, "Downloaded video is unexpectedly small"
                report["download"] = {"suggested_filename": download.suggested_filename, "saved_as": output_path.name, "bytes": output_path.stat().st_size}
                page.screenshot(path=str(work_dir / "03-export-complete.png"), full_page=True)
                print("Checking streams, duration, full decoding, and edited Chinese glyph pixels…")
                report["media"] = verify_media(source_path, output_path, export_options, cue)
                assert not any(issues.values()), issues
                report["status"] = "passed"
            except BaseException:
                page.screenshot(path=str(work_dir / "failure.png"), full_page=True)
                raise
            finally:
                (work_dir / "final-page.html").write_text(page.content(), encoding="utf-8")
                context.tracing.stop(path=str(work_dir / "browser-trace.zip"))
                browser.close()
                browser = None
    print(f"PASS: first export contains edited Chinese subtitles, H.264 video, and AAC audio. Evidence: {work_dir}")
except BaseException as error:
    report["status"] = "failed"
    report["error"] = str(error)
    report["traceback"] = traceback.format_exc()
    raise
finally:
    write_json("verification.json", report)
    if browser is not None:
        browser.close()
    if server is not None:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
PY
