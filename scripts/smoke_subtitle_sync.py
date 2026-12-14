#!/usr/bin/env python3
"""Exercise subtitle offset calibration through the local web editor."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from captioncut.subtitles import SubtitleCue, read_srt


PRIMARY_SRT = (
    "1\n00:00:00,600 --> 00:00:00,900\n第一句\n\n"
    "2\n00:00:02,000 --> 00:00:02,750\n第二句\n\n"
    "3\n00:00:03,500 --> 00:00:04,400\n第三句\n"
)
SECONDARY_SRT = (
    "1\n00:00:00,650 --> 00:00:00,850\nFirst line\n\n"
    "2\n00:00:02,100 --> 00:00:02,650\nSecond line\n\n"
    "3\n00:00:03,400 --> 00:00:04,200\nThird line\n"
)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="使用本机 CaptionCut 服务和 Chromium 校准双语字幕偏移，并保留验证证据。"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="证据输出目录；省略时保留在系统临时目录中。不会安装依赖或浏览器。",
    )
    return parser.parse_args(argv)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _preflight() -> None:
    for executable in ("ffmpeg", "ffprobe"):
        if shutil.which(executable) is None:
            raise RuntimeError(f"缺少 {executable}；请先安装本机依赖后重试（此脚本不会安装依赖）。")

    for executable in ("ffmpeg", "ffprobe"):
        subprocess.run(
            [executable, "-version"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "缺少 Playwright Python 依赖；请按开发文档准备依赖后重试（此脚本不会安装依赖）。"
        ) from error

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            browser.close()
    except Exception as error:
        raise RuntimeError(
            "Playwright Chromium 无法启动；请先准备可用的 Chromium（此脚本不会安装浏览器）。"
        ) from error


def _create_fixtures(directory: Path) -> tuple[Path, Path, Path]:
    video = directory / "subtitle-sync-fixture.mp4"
    primary = directory / "primary.srt"
    secondary = directory / "secondary.srt"
    primary.write_text(PRIMARY_SRT, encoding="utf-8")
    secondary.write_text(SECONDARY_SRT, encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=15:d=6",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-t",
            "6",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+faststart",
            str(video),
        ],
        check=True,
        timeout=30,
    )
    subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=10,
    )
    return video, primary, secondary


def _start_server(workspace: Path, log_path: Path) -> tuple[subprocess.Popen[bytes], str]:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    existing_path = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        [source_path, existing_path] if existing_path else [source_path]
    )
    environment["PYTHONUNBUFFERED"] = "1"
    log_file = log_path.open("wb")
    server: subprocess.Popen[bytes] | None = None
    try:
        server = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-m",
                "captioncut.cli",
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--workspace",
                str(workspace),
            ],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 20
        url_pattern = re.compile(r"http://127\.0\.0\.1:(\d+)")
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError(f"CaptionCut 服务提前退出，详见 {log_path}")
            match = url_pattern.search(log_path.read_text(encoding="utf-8", errors="replace"))
            if match:
                base_url = match.group(0)
                try:
                    with urllib.request.urlopen(base_url, timeout=1) as response:
                        if response.status == 200:
                            return server, base_url
                except OSError:
                    pass
            time.sleep(0.05)
        raise RuntimeError(f"CaptionCut 服务未能在 20 秒内启动，详见 {log_path}")
    except BaseException:
        _stop_server(server)
        raise
    finally:
        log_file.close()


def _preview_at(page, seconds: float, expected: str) -> None:
    page.locator("#video").evaluate(
        "(video, time) => { video.pause(); video.currentTime = time; }", seconds
    )
    page.wait_for_function(
        "expected => document.querySelector('#captionPreview').textContent === expected",
        arg=expected,
        timeout=5000,
    )
    page.wait_for_function(
        "seconds => Math.abs(document.querySelector('#video').currentTime - seconds) < 0.1",
        arg=seconds,
        timeout=5000,
    )


def _assert_cues(path: Path, expected: list[SubtitleCue]) -> None:
    actual = read_srt(path)
    if actual != expected:
        raise AssertionError(f"{path.name} 内容不符：期望 {expected!r}，实际 {actual!r}")


def _stop_server(server: subprocess.Popen[bytes] | None) -> None:
    if server is None or server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def _write_validation(
    evidence: Path,
    *,
    completed: bool,
    checks: dict[str, bool],
    original_hashes: dict[Path, str],
    console_errors: list[str],
    page_errors: list[str],
    http_5xx: list[int],
    preview_times: list[dict[str, float | int]],
    changed_fixtures: list[str],
) -> None:
    checks["original_fixture_hashes_unchanged"] = bool(original_hashes) and not changed_fixtures
    checks["browser_console_clean"] = not console_errors
    checks["browser_page_clean"] = not page_errors
    checks["http_5xx_absent"] = not http_5xx
    files = sorted(
        path.name
        for path in evidence.iterdir()
        if path.is_file() and path.name != "validation.json"
    )
    manifest = {
        "schema_version": 1,
        "result": "passed" if completed and all(checks.values()) else "failed",
        "checks": checks,
        "input_sha256": {path.name: digest for path, digest in original_hashes.items()},
        "browser_errors": {
            "console_error_count": len(console_errors),
            "page_error_count": len(page_errors),
            "http_5xx_count": len(http_5xx),
        },
        "preview_timestamps_seconds": preview_times,
        "evidence_files": files,
    }
    (evidence / "validation.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.output_dir is None:
        temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
        temporary_root.mkdir(parents=True, exist_ok=True)
        evidence = Path(tempfile.mkdtemp(prefix="captioncut-subtitle-sync-", dir=temporary_root))
    else:
        evidence = args.output_dir.expanduser().resolve()
        evidence.mkdir(parents=True, exist_ok=True)
    print(f"证据目录：{evidence}", flush=True)

    checks = {
        "video_imported": False,
        "bilingual_tracks_matched": False,
        "positive_offset_preview_and_export": False,
        "negative_offset_preview_and_export": False,
        "offset_reset_and_baseline_export": False,
        "near_zero_negative_rejected": False,
        "corrected_offset_export": False,
        "original_fixture_hashes_unchanged": False,
        "browser_console_clean": False,
        "browser_page_clean": False,
        "http_5xx_absent": False,
    }
    original_hashes: dict[Path, str] = {}
    server: subprocess.Popen[bytes] | None = None
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_5xx: list[int] = []
    preview_times: list[dict[str, float | int]] = []
    changed_fixtures: list[str] = []
    completed = False

    try:
        _preflight()
        video_fixture, primary_fixture, secondary_fixture = _create_fixtures(evidence)
        fixtures = (video_fixture, primary_fixture, secondary_fixture)
        original_hashes = {path: _sha256(path) for path in fixtures}
        server, base_url = _start_server(evidence / "workspace", evidence / "server.log")
        from playwright.sync_api import expect, sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(
                    accept_downloads=True,
                    viewport={"width": 1440, "height": 1100},
                )
                page.on(
                    "console",
                    lambda message: console_errors.append(message.text)
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on(
                    "response",
                    lambda response: http_5xx.append(response.status)
                    if response.status >= 500
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(video_fixture))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                expect(page.locator("#status")).to_contain_text("已导入")
                checks["video_imported"] = True

                page.locator("#subtitleFile").set_input_files(str(primary_fixture))
                expect(page.locator("#segments .segment")).to_have_count(3)
                page.locator("#secondarySubtitleFile").set_input_files(str(secondary_fixture))
                expect(page.locator("#segments .bilingual-row")).to_have_count(3)
                expect(page.locator("#segments .is-unmatched")).to_have_count(0)
                expect(page.locator("#subtitleMode")).to_have_value("bilingual")
                checks["bilingual_tracks_matched"] = True

                page.locator("#offset").fill("750")
                page.locator("#applyOffset").click()
                expect(page.locator("#offsetStatus")).to_contain_text("当前已应用偏移：750 毫秒")
                for cue_time, caption in (
                    (1.5, "第一句\nFirst line"),
                    (3.0, "第二句\nSecond line"),
                    (4.5, "第三句\nThird line"),
                ):
                    _preview_at(page, cue_time, caption)
                    preview_times.append({"offset_ms": 750, "video_time_seconds": cue_time})
                page.screenshot(path=str(evidence / "preview-plus-750ms.png"), full_page=True)

                with page.expect_download(timeout=15000) as download_info:
                    page.locator("#exportSrt").click()
                positive_export = evidence / "shifted-plus-750ms.srt"
                download_info.value.save_as(str(positive_export))
                _assert_cues(
                    positive_export,
                    [
                        SubtitleCue(1.35, 1.65, "第一句\nFirst line"),
                        SubtitleCue(2.75, 3.5, "第二句\nSecond line"),
                        SubtitleCue(4.15, 5.15, "第三句\nThird line"),
                    ],
                )

                page.locator("#offset").fill("-250")
                page.locator("#applyOffset").click()
                expect(page.locator("#offsetStatus")).to_contain_text("当前已应用偏移：-250 毫秒")
                for cue_time, caption in (
                    (0.5, "第一句\nFirst line"),
                    (2.0, "第二句\nSecond line"),
                    (3.5, "第三句\nThird line"),
                ):
                    _preview_at(page, cue_time, caption)
                    preview_times.append({"offset_ms": -250, "video_time_seconds": cue_time})
                page.screenshot(path=str(evidence / "preview-minus-250ms.png"), full_page=True)

                with page.expect_download(timeout=15000) as download_info:
                    page.locator("#exportSrt").click()
                negative_export = evidence / "shifted-minus-250ms.srt"
                download_info.value.save_as(str(negative_export))
                _assert_cues(
                    negative_export,
                    [
                        SubtitleCue(0.35, 0.65, "第一句\nFirst line"),
                        SubtitleCue(1.75, 2.5, "第二句\nSecond line"),
                        SubtitleCue(3.15, 4.15, "第三句\nThird line"),
                    ],
                )
                checks["positive_offset_preview_and_export"] = True
                checks["negative_offset_preview_and_export"] = True

                page.locator("#resetOffset").click()
                expect(page.locator("#offset")).to_have_value("0")
                expect(page.locator("#offsetStatus")).to_contain_text("当前已应用偏移：0 毫秒")
                expect(page.locator("#offsetAffected")).to_be_hidden()
                with page.expect_download(timeout=15000) as download_info:
                    page.locator("#exportSrt").click()
                baseline_export = evidence / "baseline.srt"
                download_info.value.save_as(str(baseline_export))
                _assert_cues(
                    baseline_export,
                    [
                        SubtitleCue(0.6, 0.9, "第一句\nFirst line"),
                        SubtitleCue(2.0, 2.75, "第二句\nSecond line"),
                        SubtitleCue(3.4, 4.4, "第三句\nThird line"),
                    ],
                )
                checks["offset_reset_and_baseline_export"] = True

                page.locator('input[aria-label="第 1 条字幕开始时间（秒）"]').fill("0.10")
                page.locator('input[aria-label="第二语言第 1 条字幕开始时间（秒）"]').fill("0.15")
                page.locator("#offset").fill("-250")
                page.locator("#applyOffset").click()
                expect(page.locator("#offsetStatus")).to_contain_text("无法应用：提前后会出现负时间")
                expect(page.locator("#offsetStatus")).to_have_class(re.compile(r"\berror\b"))
                expect(page.locator("#offsetAffected")).to_be_visible()
                expect(page.locator("#offsetAffected li")).to_have_count(2)
                expect(page.locator("#exportSrt")).to_be_enabled()
                _preview_at(page, 0.5, "第一句\nFirst line")
                page.screenshot(path=str(evidence / "near-zero-negative-warning.png"), full_page=True)
                checks["near_zero_negative_rejected"] = True

                page.locator("#offset").fill("-50")
                page.locator("#applyOffset").click()
                expect(page.locator("#offsetStatus")).to_contain_text("当前已应用偏移：-50 毫秒")
                expect(page.locator("#offsetAffected")).to_be_hidden()
                _preview_at(page, 0.5, "第一句\nFirst line")
                preview_times.append({"offset_ms": -50, "video_time_seconds": 0.5})
                with page.expect_download(timeout=15000) as download_info:
                    page.locator("#exportSrt").click()
                corrected_export = evidence / "near-zero-corrected-minus-50ms.srt"
                download_info.value.save_as(str(corrected_export))
                _assert_cues(
                    corrected_export,
                    [
                        SubtitleCue(0.05, 0.85, "第一句\nFirst line"),
                        SubtitleCue(1.95, 2.7, "第二句\nSecond line"),
                        SubtitleCue(3.35, 4.35, "第三句\nThird line"),
                    ],
                )
                page.screenshot(path=str(evidence / "near-zero-corrected-minus-50ms.png"), full_page=True)
                checks["corrected_offset_export"] = True
            finally:
                browser.close()

        if console_errors:
            raise AssertionError(f"浏览器记录到 {len(console_errors)} 条 console.error")
        if page_errors:
            raise AssertionError(f"浏览器记录到 {len(page_errors)} 条 pageerror")
        if http_5xx:
            raise AssertionError(f"服务返回 {len(http_5xx)} 个 HTTP 5xx 响应")
        completed = True
    finally:
        _stop_server(server)
        changed_fixtures = [
            path.name for path, digest in original_hashes.items() if _sha256(path) != digest
        ]
        _write_validation(
            evidence,
            completed=completed,
            checks=checks,
            original_hashes=original_hashes,
            console_errors=console_errors,
            page_errors=page_errors,
            http_5xx=http_5xx,
            preview_times=preview_times,
            changed_fixtures=changed_fixtures,
        )
        if changed_fixtures:
            raise AssertionError(
                f"冒烟测试修改了输入 fixture：{', '.join(changed_fixtures)}"
            )

    if console_errors or page_errors or http_5xx:
        raise AssertionError("浏览器错误或 HTTP 5xx 检查未通过；详见 validation.json。")

    print("字幕双语预览、正负偏移、重置和负时间拒绝均通过。")
    print(f"截图与导出证据保留于：{evidence}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
