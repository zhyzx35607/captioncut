from __future__ import annotations

import hashlib
import json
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
    frame_width, frame_height = 320, 180
    font_size = 22
    position_y = 80
    primary = tmp_path / "原文.srt"
    secondary = tmp_path / "译文.srt"
    primary_text = "你好世界\n多行中文测试"
    primary.write_text(
        f"1\n00:00:00,500 --> 00:00:01,500\n{primary_text}\n\n"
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
                with page.expect_response(lambda response: response.url.endswith("/api/upload")) as upload:
                    page.locator("#videoFile").set_input_files(str(source))
                video_name = upload.value.json()["video"]
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#subtitleFile").set_input_files(str(primary))
                expect(page.locator("#segments .segment")).to_have_count(2)
                page.locator("#secondarySubtitleFile").set_input_files(str(secondary))
                expect(page.locator("#bilingualSummary")).to_contain_text(
                    "已匹配 1 对 · 未匹配主字幕 1 条 · 未匹配第二语言 1 条"
                )
                expect(page.locator("#bilingualSummary")).to_contain_text("存在未匹配字幕，双语导出已停用")
                expect(page.locator("#bilingualSummary")).to_have_class("bilingual-summary has-warning")
                expect(page.locator("#segments .bilingual-row")).to_have_count(3)
                expect(page.locator("#segments .is-unmatched")).to_have_count(2)
                expect(page.locator("#exportSrt")).to_be_disabled()
                expect(page.locator("#exportVideo")).to_be_disabled()
                expect(page.locator("#replaceExport")).to_be_disabled()
                first = page.locator('#segments .segment[data-index="0"]')
                expect(first.locator("textarea").nth(0)).to_have_value(primary_text)
                expect(first.locator("textarea").nth(1)).to_have_value("Hello world")
                expect(first.locator(".bilingual-conflicts")).to_contain_text("主字幕 #1：0.500–1.500 秒")
                expect(first.locator(".bilingual-conflicts")).to_contain_text("第二语言 #1：0.650–1.450 秒")

                page.locator("#subtitleMode").select_option("primary")
                expect(page.locator("#exportSrt")).to_be_enabled()
                expect(page.locator("#exportVideo")).to_be_enabled()
                expect(page.locator("#replaceExport")).to_be_enabled()
                monolingual = evidence / "网页单语.srt"
                with page.expect_download() as mono_download:
                    page.locator("#exportSrt").click()
                mono_download.value.save_as(monolingual)
                assert read_srt(monolingual) == [
                    SubtitleCue(0.5, 1.5, primary_text),
                    SubtitleCue(2.0, 2.5, "欢迎回来"),
                ]
                page.locator("#subtitleMode").select_option("bilingual")
                expect(page.locator("#exportSrt")).to_be_disabled()

                page.get_by_label("主字幕第 2 条匹配的第二语言", exact=True).select_option("1")
                expect(page.locator("#segments .is-unmatched")).to_have_count(0)
                expect(page.locator("#bilingualSummary")).to_contain_text("时间冲突")
                expect(page.locator("#exportSrt")).to_be_disabled()
                expect(page.locator("#exportVideo")).to_be_disabled()
                expect(page.locator('#segments .segment[data-index="1"] .bilingual-conflicts')).to_contain_text(
                    "第二语言 #2：2.600–2.900 秒"
                )
                conflict_request = urllib.request.Request(
                    f"{base}/api/subtitles/export",
                    data=json.dumps({
                        "video": video_name,
                        "segments": [
                            {"start": 0.5, "end": 1.5, "text": primary_text},
                            {"start": 2.0, "end": 2.5, "text": "欢迎回来"},
                        ],
                        "secondary_segments": [
                            {"start": 0.65, "end": 1.45, "text": "Hello world"},
                            {"start": 2.6, "end": 2.9, "text": "Welcome bak"},
                        ],
                        "pairs": {"0": 0, "1": 1},
                        "subtitle_mode": "bilingual",
                    }, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                try:
                    with urllib.request.urlopen(conflict_request) as response:
                        raise AssertionError(f"冲突双语导出应返回 409，实际为 {response.status}")
                except urllib.error.HTTPError as error:
                    assert error.code == 409
                    conflict_result = json.loads(error.read())
                assert conflict_result["code"] == "alignment_conflicts"
                assert conflict_result["conflicts"]
                page.get_by_label("第二语言第 1 条字幕开始时间（秒）", exact=True).fill("0.5")
                page.get_by_label("第二语言第 1 条字幕结束时间（秒）", exact=True).fill("1.5")
                page.get_by_label("第二语言第 2 条字幕开始时间（秒）", exact=True).fill("2")
                page.get_by_label("第二语言第 2 条字幕结束时间（秒）", exact=True).fill("2.5")
                expect(page.locator("#bilingualSummary")).not_to_have_class("bilingual-summary has-warning")
                expect(page.locator("#exportSrt")).to_be_enabled()
                expect(page.locator("#exportVideo")).to_be_enabled()
                page.get_by_label("第二语言第 2 条字幕文本", exact=True).fill("Welcome back")
                page.locator("#video").evaluate("video => { video.pause(); video.currentTime = 0.9; }")
                for mode, text in (
                    ("primary", primary_text),
                    ("secondary", "Hello world"),
                    ("bilingual", f"{primary_text}\nHello world"),
                ):
                    page.locator("#subtitleMode").select_option(mode)
                    expect(page.locator("#captionPreview")).to_have_text(text)

                page.locator("#styleFontSize").fill(str(font_size))
                page.locator("#stylePositionY").evaluate(
                    "(input, position) => { input.value = position; input.dispatchEvent(new Event('input', {bubbles: true})); }",
                    str(position_y),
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
                assert saved["style"]["font_size"] == font_size
                assert saved["style"]["position_y"] == position_y

                page.reload(wait_until="domcontentloaded")
                page.locator("#projectSelect").select_option(saved["video"])
                page.locator("#loadProject").click()
                expect(page.locator("#bilingualSummary")).to_contain_text("已匹配 2 对")
                expect(page.locator("#subtitleMode")).to_have_value("bilingual")
                expect(page.get_by_label("第二语言第 2 条字幕文本", exact=True)).to_have_value("Welcome back")
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#video").evaluate("video => { video.currentTime = 0.9; }")
                expect(page.locator("#captionPreview")).to_have_text(f"{primary_text}\nHello world")
                page.locator(".preview").screenshot(path=str(evidence / "双语播放器预览.png"))

                merged = evidence / "网页合并双语.srt"
                with page.expect_download() as srt_download:
                    page.locator("#exportSrt").click()
                srt_download.value.save_as(merged)
                assert read_srt(merged) == [
                    SubtitleCue(0.5, 1.5, f"{primary_text}\nHello world"),
                    SubtitleCue(2.0, 2.5, "欢迎回来\nWelcome back"),
                ]
                output = evidence / "网页双语成片.mp4"
                with page.expect_download(timeout=60_000) as video_download:
                    page.locator("#exportVideo").click()
                video_download.value.save_as(output)
            finally:
                browser.close()

        duration = float(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(output),
        ], text=True))
        assert abs(duration - 3.0) < 0.15
        baseline = tmp_path / "无字幕成片.mp4"
        render_video(source, [], baseline)
        plain, rendered = _frame(baseline), _frame(output)
        assert len(plain) == len(rendered) == frame_width * frame_height * 3
        center_y = round(frame_height * position_y / 100)
        for top, bottom in ((center_y - font_size, center_y), (center_y, center_y + font_size)):
            changed = sum(
                abs(plain[offset] - rendered[offset]) > 20
                for y in range(top, bottom)
                for offset in range(y * frame_width * 3, (y + 1) * frame_width * 3)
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
