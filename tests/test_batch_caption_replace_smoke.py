import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from captioncut.subtitles import SubtitleCue, read_srt, read_vtt, write_srt


def _frame(video: Path, second: float) -> bytes:
    return subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(second),
            "-i", str(video), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout


def _red_pixels(frame: bytes) -> int:
    return sum(
        frame[index] > 100
        and frame[index] > frame[index + 1] * 1.5
        and frame[index] > frame[index + 2] * 1.5
        for index in range(0, len(frame), 3)
    )


def test_editor_previews_and_applies_partial_batch_replacement_before_export(tmp_path):
    from playwright.sync_api import sync_playwright

    root = Path(__file__).parents[1]
    example_srt = root / "examples" / "sample.srt"
    cues = read_srt(example_srt)
    test_cues = [
        SubtitleCue(0.5, 1.2, cues[0].text),
        SubtitleCue(1.2, 2.0, cues[1].text),
        SubtitleCue(2.0, 2.9, cues[2].text),
    ]
    misspelled_cues = [
        SubtitleCue(0.1, 0.4, f"{cues[0].text}剪影"),
        *[
            SubtitleCue(cue.start, cue.end, f"{cue.text}剪影")
            for cue in test_cues
        ],
    ]
    imported_srt = tmp_path / "示例字幕.srt"
    write_srt(misspelled_cues, imported_srt)
    original_srt_bytes = imported_srt.read_bytes()
    expected_cues = [
        SubtitleCue(0.1, 0.4, "清晨，光线缓缓铺开。剪映"),
        SubtitleCue(test_cues[0].start, test_cues[0].end, "清晨，光线缓缓铺开。剪影"),
        SubtitleCue(test_cues[1].start, test_cues[1].end, "一段想法，值得被认真记录。剪映"),
        SubtitleCue(test_cues[2].start, test_cues[2].end, "把每个瞬间，剪成自己的故事。剪映"),
    ]

    port_socket = socket.socket()
    port_socket.bind(("127.0.0.1", 0))
    port = port_socket.getsockname()[1]
    port_socket.close()
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"

    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut 服务未能启动")
            try:
                with urllib.request.urlopen(base, timeout=1) as response:
                    assert b"CaptionCut" in response.read()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                browser_errors = []

                def record_console_error(message):
                    if message.type == "error":
                        browser_errors.append(f"console: {message.text}")

                page.on("console", record_console_error)
                page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
                page.on(
                    "response",
                    lambda response: browser_errors.append(
                        f"HTTP {response.status}: {response.url}"
                    )
                    if response.status >= 500
                    else None,
                )
                page.goto(base, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(root / "tests" / "fixtures" / "sample.mp4"))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#subtitleFile").set_input_files(str(imported_srt))
                page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 4")
                page.locator("#replaceOldText").fill("剪影")
                page.locator("#replaceNewText").fill("剪映")
                page.wait_for_function("() => !document.querySelector('#replaceFind').disabled")

                page.locator("#replaceOldText").fill("不存在的词语")
                page.wait_for_function("() => !document.querySelector('#replaceFind').disabled")
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/replace/preview")
                ) as no_match_response:
                    page.locator("#replaceFind").click()
                assert no_match_response.value.status == 200
                assert no_match_response.value.json() == {"matches": [], "count": 0}
                page.wait_for_function(
                    "() => document.querySelector('#replaceStatus').textContent.includes('没有找到包含该原词的字幕')"
                )
                assert page.locator("#replaceHits .replace-hit").count() == 0

                page.locator("#replaceOldText").fill("剪影")
                page.wait_for_function("() => !document.querySelector('#replaceFind').disabled")
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/replace/preview")
                ) as srt_preview_response:
                    page.locator("#replaceFind").click()
                assert srt_preview_response.value.status == 200
                srt_preview_result = srt_preview_response.value.json()
                assert srt_preview_result["count"] == 4
                assert [match["index"] for match in srt_preview_result["matches"]] == [0, 1, 2, 3]
                page.wait_for_function("() => document.querySelectorAll('#replaceHits .replace-hit').length === 4")
                hits = page.locator("#replaceHits .replace-hit")
                assert "第 1 条字幕 · 0.10–0.40 秒" in hits.nth(0).locator(".replace-hit-time").text_content()
                assert "铺开。剪影" in hits.nth(0).locator(".replace-hit-diff > span").nth(0).text_content()
                assert "铺开。剪映" in hits.nth(0).locator(".replace-hit-diff > span").nth(1).text_content()

                hits.nth(1).locator("input").uncheck()
                assert page.locator("#replaceSelectionCount").text_content() == "共 4 条命中 · 已选 3 条"
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/replace/apply")
                ) as srt_apply_response:
                    page.locator("#replaceApply").click()
                assert srt_apply_response.value.status == 200
                srt_apply_result = srt_apply_response.value.json()
                assert [match["index"] for match in srt_apply_result["applied"]] == [0, 2, 3]
                page.wait_for_function(
                    "() => document.querySelectorAll('#replaceHits .replace-hit').length === 1"
                )
                assert page.locator("#replaceHits .replace-hit-time").text_content().startswith("第 2 条字幕")
                assert [row.locator("textarea").input_value() for row in page.locator("#segments .segment").all()] == [
                    expected_cues[0].text,
                    misspelled_cues[1].text,
                    expected_cues[2].text,
                    expected_cues[3].text,
                ]

                page.locator("#styleColor").fill("#ff2020")
                page.locator("#video").evaluate("video => { video.currentTime = 0.2; }")
                page.wait_for_function(
                    "text => document.querySelector('#captionPreview').textContent === text",
                    arg=expected_cues[0].text,
                )

                with page.expect_response(lambda response: response.url.endswith("/api/subtitles/export")) as srt_response:
                    page.locator("#replaceExport").click()
                assert srt_response.value.ok, srt_response.value.text()
                srt_result = srt_response.value.json()
                exported_srt = tmp_path / "最终字幕.srt"
                with urllib.request.urlopen(base + srt_result["url"]) as response:
                    exported_srt.write_bytes(response.read())
                assert read_srt(exported_srt) == expected_cues
                assert imported_srt.read_bytes() == original_srt_bytes

                with page.expect_response(
                    lambda response: response.url.endswith("/api/video/export"), timeout=60_000
                ) as video_response:
                    page.locator("#exportVideo").click()
                video_export = video_response.value.json()
                request_data = json.loads(video_response.value.request.post_data)
                assert request_data["segments"] == [
                    {"start": cue.start, "end": cue.end, "text": cue.text}
                    for cue in expected_cues
                ]
                output_video = tmp_path / video_export["name"]
                with urllib.request.urlopen(base + video_export["url"], timeout=30) as response:
                    output_video.write_bytes(response.read())
                duration = float(subprocess.check_output(
                    [
                        "ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=noprint_wrappers=1:nokey=1", str(output_video),
                    ],
                    text=True,
                ))
                assert abs(duration - 3.0) < 0.12
                assert _red_pixels(_frame(output_video, 0.2)) > _red_pixels(
                    _frame(root / "tests" / "fixtures" / "sample.mp4", 0.2)
                ) + 10

                imported_vtt = tmp_path / "示例字幕.vtt"
                imported_vtt.write_text(
                    "WEBVTT\n\n"
                    "开场\n"
                    "00:00:00.100 --> 00:00:00.400\n"
                    "清晨，光线缓缓铺开。剪影\n\n"
                    "正文\n"
                    "00:00:01.200 --> 00:00:02.000\n"
                    "一段想法，值得被认真记录。\n第二行剪影\n\n"
                    "结尾\n"
                    "00:00:02.100 --> 00:00:02.900\n"
                    "把每个瞬间，剪成自己的故事。剪影\n",
                    encoding="utf-8",
                )
                original_vtt_bytes = imported_vtt.read_bytes()
                original_vtt_cues = read_vtt(imported_vtt)
                expected_vtt_cues = [
                    SubtitleCue(cue.start, cue.end, cue.text.replace("剪影", "剪映"))
                    if index != 1
                    else cue
                    for index, cue in enumerate(original_vtt_cues)
                ]
                page.locator("#subtitleFile").set_input_files(str(imported_vtt))
                page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 3")
                assert [
                    row.locator("textarea").input_value()
                    for row in page.locator("#segments .segment").all()
                ] == [cue.text for cue in original_vtt_cues]
                page.locator("#replaceOldText").fill("剪影")
                page.locator("#replaceNewText").fill("剪映")
                page.wait_for_function("() => !document.querySelector('#replaceFind').disabled")
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/replace/preview")
                ) as vtt_preview_response:
                    page.locator("#replaceFind").click()
                assert vtt_preview_response.value.status == 200
                vtt_preview_result = vtt_preview_response.value.json()
                assert vtt_preview_result["count"] == 3
                assert [match["index"] for match in vtt_preview_result["matches"]] == [0, 1, 2]
                page.wait_for_function("() => document.querySelectorAll('#replaceHits .replace-hit').length === 3")
                page.locator("#replaceHits .replace-hit").nth(1).locator("input").uncheck()
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/replace/apply")
                ) as vtt_apply_response:
                    page.locator("#replaceApply").click()
                assert vtt_apply_response.value.status == 200
                vtt_apply_result = vtt_apply_response.value.json()
                assert [match["index"] for match in vtt_apply_result["applied"]] == [0, 2]
                page.wait_for_function(
                    "() => document.querySelectorAll('#replaceHits .replace-hit').length === 1"
                )
                assert [
                    row.locator("textarea").input_value()
                    for row in page.locator("#segments .segment").all()
                ] == [cue.text for cue in expected_vtt_cues]
                page.locator("#subtitleExportFormat").select_option("vtt")
                assert "WebVTT" in page.locator("#replaceExport").text_content()
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/export")
                ) as vtt_export_response, page.expect_download() as vtt_download:
                    page.locator("#replaceExport").click()
                assert vtt_export_response.value.status == 200
                vtt_export_result = vtt_export_response.value.json()
                assert vtt_export_result["format"] == "vtt"
                assert vtt_export_result["name"].endswith(".vtt")
                assert vtt_download.value.suggested_filename.endswith(".vtt")
                exported_vtt = tmp_path / vtt_download.value.suggested_filename
                vtt_download.value.save_as(exported_vtt)
                assert read_vtt(exported_vtt) == expected_vtt_cues
                assert imported_vtt.read_bytes() == original_vtt_bytes
                assert not browser_errors, "浏览器发生错误：" + "; ".join(browser_errors)
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
