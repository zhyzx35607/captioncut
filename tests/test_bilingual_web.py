from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from captioncut.subtitles import SubtitleCue, read_srt
from captioncut.video.render import render_video


def _frame(video: Path) -> bytes:
    return subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", "0.9", "-i", str(video),
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ])


def test_editor_aligns_corrects_reopens_and_exports_bilingual_video(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    root = Path(__file__).resolve().parents[1]
    source = root / "tests" / "fixtures" / "sample.mp4"
    primary = tmp_path / "原文.srt"
    secondary = tmp_path / "译文.srt"
    primary.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n你好世界\n\n"
        "2\n00:00:02,000 --> 00:00:02,500\n欢迎回来\n",
        encoding="utf-8",
    )
    secondary.write_text(
        "1\n00:00:00,650 --> 00:00:01,450\nHello world\n\n"
        "2\n00:00:02,600 --> 00:00:02,900\nWelcome bak\n",
        encoding="utf-8",
    )
    originals = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (primary, secondary)]
    evidence = Path(os.environ.get("CAPTIONCUT_VERIFY_DIR", str(tmp_path)))
    evidence.mkdir(parents=True, exist_ok=True)
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 10
        while True:
            assert server.poll() is None, "CaptionCut 服务未能启动"
            try:
                with urllib.request.urlopen(base, timeout=1) as response:
                    assert response.status == 200
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True, viewport={"width": 1440, "height": 1100})
                page.goto(base, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#subtitleFile").set_input_files(str(primary))
                expect(page.locator("#segments .segment")).to_have_count(2)
                page.locator("#secondarySubtitleFile").set_input_files(str(secondary))
                expect(page.locator("#bilingualSummary")).to_contain_text(
                    "已匹配 1 对 · 未匹配主字幕 1 条 · 未匹配第二语言 1 条"
                )
                expect(page.locator("#segments .bilingual-row")).to_have_count(3)
                expect(page.locator("#segments .is-unmatched")).to_have_count(2)
                first = page.locator('#segments .segment[data-index="0"]')
                expect(first.locator("textarea").nth(0)).to_have_value("你好世界")
                expect(first.locator("textarea").nth(1)).to_have_value("Hello world")

                page.get_by_label("主字幕第 2 条匹配的第二语言", exact=True).select_option("1")
                expect(page.locator("#segments .is-unmatched")).to_have_count(0)
                page.get_by_label("第二语言第 2 条字幕文本", exact=True).fill("Welcome back")
                page.locator("#video").evaluate("video => { video.pause(); video.currentTime = 0.9; }")
                for mode, text in (
                    ("primary", "你好世界"),
                    ("secondary", "Hello world"),
                    ("bilingual", "你好世界\nHello world"),
                ):
                    page.locator("#subtitleMode").select_option(mode)
                    expect(page.locator("#captionPreview")).to_have_text(text)
                    expected_transform = "translate(-50%, -100%)" if mode == "bilingual" else "translate(-50%, -50%)"
                    assert page.locator("#captionPreview").evaluate("element => element.style.transform") == expected_transform

                page.locator("#styleFontSize").fill("22")
                page.locator("#stylePositionY").evaluate(
                    "input => { input.value = '80'; input.dispatchEvent(new Event('input', {bubbles: true})); }"
                )
                with page.expect_response(
                    lambda response: response.url.endswith("/api/project")
                    and response.request.method == "POST"
                    and response.request.post_data_json["name"] == "双语冒烟项目"
                ) as saved_response:
                    page.locator("#projectName").fill("双语冒烟项目")
                saved = saved_response.value.json()
                assert saved["pairs"] == {"0": 0, "1": 1}
                assert saved["secondary_segments"][1]["text"] == "Welcome back"
                assert saved["subtitle_mode"] == "bilingual"

                page.reload(wait_until="domcontentloaded")
                page.locator("#projectSelect").select_option(saved["video"])
                page.locator("#loadProject").click()
                expect(page.locator("#bilingualSummary")).to_contain_text("已匹配 2 对")
                expect(page.locator("#subtitleMode")).to_have_value("bilingual")
                expect(page.get_by_label("第二语言第 2 条字幕文本", exact=True)).to_have_value("Welcome back")
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#video").evaluate("video => { video.currentTime = 0.9; }")
                expect(page.locator("#captionPreview")).to_have_text("你好世界\nHello world")
                page.locator(".preview").screenshot(path=str(evidence / "双语播放器预览.png"))

                merged = evidence / "网页合并双语.srt"
                with page.expect_download() as srt_download:
                    page.locator("#exportSrt").click()
                srt_download.value.save_as(merged)
                assert merged.is_file() and merged.stat().st_size > 0
                assert read_srt(merged) == [
                    SubtitleCue(0.5, 1.5, "你好世界\nHello world"),
                    SubtitleCue(2.0, 2.9, "欢迎回来\nWelcome back"),
                ]
                output = evidence / "网页双语成片.mp4"
                with page.expect_download(timeout=60_000) as video_download:
                    page.locator("#exportVideo").click()
                video_download.value.save_as(output)
            finally:
                browser.close()

        assert output.is_file() and output.stat().st_size > 0
        duration = float(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(output),
        ], text=True))
        assert abs(duration - 3.0) < 0.15
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"], check=True)
        baseline = tmp_path / "无字幕成片.mp4"
        render_video(source, [], baseline)
        plain, rendered = _frame(baseline), _frame(output)
        assert len(plain) == len(rendered) == 320 * 180 * 3
        for top, bottom in ((90, 123), (124, 150)):
            changed = sum(
                abs(plain[offset] - rendered[offset]) > 20
                for y in range(top, bottom)
                for offset in range(y * 320 * 3, (y + 1) * 320 * 3)
            )
            assert changed > 100, "上下两行字幕都应真实烧录到视频画面"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-ss", "0.9", "-i", str(output),
            "-frames:v", "1", str(evidence / "网页双语烧录画面.png"),
        ], check=True)
        assert [hashlib.sha256(path.read_bytes()).hexdigest() for path in (primary, secondary)] == originals
    finally:
        server.terminate()
        server.wait(timeout=10)
