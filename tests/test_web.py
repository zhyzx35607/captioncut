import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import pytest

from captioncut.subtitle_styles import normalize_style
from captioncut.subtitles import SubtitleCue, parse_srt, read_vtt


def _frame(video: Path, second: float) -> bytes:
    return subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(second),
            "-i", str(video), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="需要本机 FFprobe")
@pytest.mark.parametrize("subtitle_format", ["srt", "vtt"])
@pytest.mark.parametrize(
    "export_options",
    [
        {"start": 2, "end": 2.5},
        {"offset": -2, "offset_scope": "selected", "offset_indexes": [0]},
    ],
    ids=["empty-range", "selected-offset-before-zero"],
)
def test_subtitle_export_rejects_empty_result_without_changing_projects(
    tmp_path: Path, subtitle_format: str, export_options: dict[str, object]
) -> None:
    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / source.name).write_bytes(source.read_bytes())
    projects = tmp_path / "projects"
    projects.mkdir()
    original_files = {"原有字幕.srt": "原有字幕保持不变\n".encode("utf-8")}
    for filename, content in original_files.items():
        (projects / filename).write_bytes(content)

    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    root = Path(__file__).parents[1]
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                raise AssertionError("字幕编辑器未能启动")
            try:
                urllib.request.urlopen(base + "/", timeout=1).close()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        payload = {
            "video": source.name,
            "segments": [{"start": 0.25, "end": 1.75, "text": "待导出的字幕"}],
            "format": subtitle_format,
            **export_options,
        }
        request = urllib.request.Request(
            base + "/api/subtitles/export",
            json.dumps(payload).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)

        assert caught.value.code == 400
        assert "没有可用字幕" in json.loads(caught.value.read())["error"]
        assert {path.name: path.read_bytes() for path in projects.iterdir()} == original_files
    finally:
        server.terminate()
        server.wait(timeout=10)


def test_local_editor_uploads_imports_and_exports_video(tmp_path):
    from playwright.sync_api import sync_playwright

    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    port_socket = socket.socket()
    port_socket.bind(("127.0.0.1", 0))
    port = port_socket.getsockname()[1]
    port_socket.close()
    root = Path(__file__).parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    server = subprocess.Popen(
        [sys.executable, "-m", "captioncut", "serve", "--port", str(port), "--workspace", str(tmp_path)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"

    def request(path, data=None, headers=None, timeout=10, method=None):
        request = urllib.request.Request(base + path, data=data, headers=headers or {}, method=method)
        return urllib.request.urlopen(request, timeout=timeout)

    def json_request(path, value=None, method=None, timeout=10):
        data = None if value is None else json.dumps(value).encode()
        headers = {} if data is None else {"Content-Type": "application/json"}
        with request(path, data, headers, timeout=timeout, method=method) as response:
            return json.load(response)

    def upload(path, filename, content_type, payload):
        boundary = "CaptionCutTestBoundary"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
        return json.load(request(path, body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}))

    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut server exited before becoming ready")
            try:
                page = request("/").read()
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

        assert b"CaptionCut" in page
        video = upload("/api/upload", "sample.mp4", "video/mp4", source.read_bytes())
        source_bytes = source.read_bytes()
        with request(video["url"], headers={"Range": "bytes=0-15"}) as response:
            assert response.status == 206
            assert response.read() == source_bytes[:16]
        with request(video["url"], headers={"Range": "bytes=-16"}) as response:
            assert response.status == 206
            assert response.read() == source_bytes[-16:]
        with request(video["url"], headers={"Range": "items=0-15"}) as response:
            assert response.status == 200
            assert response.read() == source_bytes
        with request(video["url"], headers={"Range": "bytes=0-3,8-11"}) as response:
            assert response.status == 200
            assert response.read() == source_bytes
        with request(video["url"], headers={"Range": "bytes=0-15"}, method="HEAD") as response:
            assert response.status == 206
            assert response.headers["Content-Length"] == "16"
            assert response.headers["Content-Range"] == f"bytes 0-15/{len(source_bytes)}"
            assert response.read() == b""
        with pytest.raises(urllib.error.HTTPError) as range_error:
            request(video["url"], headers={"Range": f"bytes={'9' * 5000}-"})
        assert range_error.value.code == 416
        assert range_error.value.headers["Content-Range"] == f"bytes */{len(source_bytes)}"
        assert range_error.value.read() == b""

        subtitles = upload(
            "/api/subtitles/import",
            "captions.srt",
            "application/x-subrip",
            b"1\n00:00:00,250 --> 00:00:01,750\nHTTP subtitle\n",
        )
        assert subtitles["format"] == "srt"
        assert subtitles["segments"] == [{"start": 0.25, "end": 1.75, "text": "HTTP subtitle"}]
        quality_subtitles = upload(
            "/api/subtitles/import",
            "quality.srt",
            "application/x-subrip",
            (
                "1\n00:00:00,000 --> 00:00:00,500\n开场\n\n"
                "2\n00:00:04,000 --> 00:00:04,200\n这条字幕速度超快内容文本\n\n"
                "3\n00:00:04,100 --> 00:00:05,000\n重叠字幕\n\n"
                "4\n00:00:03,900 --> 00:00:04,000\n倒退\n"
            ).encode("utf-8"),
        )
        assert quality_subtitles["quality"]["issue_count"] == 4
        assert [issue["kind"] for issue in quality_subtitles["quality"]["issues"]] == [
            "out_of_order",
            "gap",
            "reading_speed",
            "overlap",
        ]
        assert [
            (issue["start"], issue["end"])
            for issue in quality_subtitles["quality"]["issues"]
        ] == [(3.9, 4.0), (0.5, 3.9), (4.0, 4.2), (4.1, 4.2)]
        order_issue = quality_subtitles["quality"]["issues"][0]
        assert (
            order_issue["cue_index"],
            order_issue["related_cue_index"],
            order_issue["cue_start"],
            order_issue["cue_end"],
            order_issue["related_cue_start"],
            order_issue["related_cue_end"],
        ) == (4, 3, 3.9, 4.0, 4.1, 5.0)
        webvtt_subtitles = upload(
            "/api/subtitles/import",
            "captions.vtt",
            "text/vtt",
            b"WEBVTT\n\n00:00:00.250 --> 00:00:01.750\nHTTP WebVTT subtitle\n",
        )
        assert webvtt_subtitles["format"] == "vtt"
        assert webvtt_subtitles["segments"] == [
            {"start": 0.25, "end": 1.75, "text": "HTTP WebVTT subtitle"}
        ]

        subtitle_export_data = {
            "video": video["video"],
            "segments": webvtt_subtitles["segments"],
            "start": 0,
            "end": 2.5,
        }
        default_srt_export = json_request("/api/subtitles/export", subtitle_export_data)
        assert default_srt_export["format"] == "srt"
        assert default_srt_export["name"].endswith(".srt")
        srt_export_path = tmp_path / default_srt_export["name"]
        with request(default_srt_export["url"]) as response:
            srt_export_path.write_bytes(response.read())
        srt_bytes = srt_export_path.read_bytes()
        with request(default_srt_export["url"], headers={"Range": "bytes=0-4"}) as response:
            assert response.status == 206
            assert response.read() == srt_bytes[:5]
        assert parse_srt(srt_export_path.read_text(encoding="utf-8")) == parse_srt(
            "1\n00:00:00,250 --> 00:00:01,750\nHTTP WebVTT subtitle\n"
        )

        vtt_export = json_request(
            "/api/subtitles/export",
            {**subtitle_export_data, "format": "vtt"},
        )
        assert vtt_export["format"] == "vtt"
        assert vtt_export["name"].endswith(".vtt")
        vtt_export_path = tmp_path / vtt_export["name"]
        with request(vtt_export["url"]) as response:
            vtt_export_path.write_bytes(response.read())
        assert read_vtt(vtt_export_path) == [SubtitleCue(0.25, 1.75, "HTTP WebVTT subtitle")]

        selected_export = json_request(
            "/api/subtitles/export",
            {
                **subtitle_export_data,
                "end": 2.75,
                "segments": [
                    {"start": 0.25, "end": 1.75, "text": "Keep this cue"},
                    {"start": 2.0, "end": 2.25, "text": "Shift this cue"},
                ],
                "offset": 0.5,
                "offset_scope": "selected",
                "offset_indexes": [1],
            },
        )
        selected_export_path = tmp_path / selected_export["name"]
        with request(selected_export["url"]) as response:
            selected_export_path.write_bytes(response.read())
        assert parse_srt(selected_export_path.read_text(encoding="utf-8")) == parse_srt(
            "1\n00:00:00,250 --> 00:00:01,750\nKeep this cue\n\n"
            "2\n00:00:02,500 --> 00:00:02,750\nShift this cue\n"
        )

        try:
            json_request(
                "/api/subtitles/export",
                {
                    **subtitle_export_data,
                    "offset_scope": "selected",
                    "offset_indexes": [1],
                },
            )
        except urllib.error.HTTPError as error:
            assert error.code == 400
        else:
            raise AssertionError("out-of-range selected subtitle index should be rejected")

        style = {
            "font_family": "DejaVu Sans",
            "font_size": 42,
            "color": "#FF2020",
            "outline_color": "#1020FF",
            "outline_width": 1.5,
            "background_color": "#102040",
            "background_opacity": 35,
            "position_x": 60,
            "position_y": 52,
        }
        saved_preset = json_request("/api/style-presets", {"name": "HTTP 样式", "style": style})["preset"]
        preset_path = f"/api/style-presets/{quote(saved_preset['id'], safe='')}"
        renamed_preset = json_request(preset_path, {"name": "已重命名样式"}, method="PATCH")["preset"]
        assert renamed_preset["name"] == "已重命名样式"
        assert renamed_preset["style"] == normalize_style(style)

        project_data = {
            "video": video["video"],
            "name": "重载验证项目",
            "segments": subtitles["segments"],
            "offset": 0,
            "style": renamed_preset["style"],
        }
        saved_project = json_request("/api/project", project_data)
        project_path = f"/api/project?video={quote(video['video'])}"
        reopened_project = json_request(project_path)
        assert reopened_project == saved_project
        assert any(item["video"] == video["video"] for item in json_request("/api/projects")["projects"])

        result = json.load(request(
            "/api/video/export",
            json.dumps({
                "video": video["video"],
                "segments": [
                    *reopened_project["segments"],
                    {"start": 2.0, "end": 2.25, "text": "Shift this cue"},
                ],
                "offset": 0.5,
                "offset_scope": "selected",
                "offset_indexes": [1],
                "end": 2.5,
                "style": reopened_project["style"],
            }).encode(),
            {"Content-Type": "application/json"},
            timeout=60,
        ))
        with request(result["url"]) as response:
            output = tmp_path / "download.mp4"
            output.write_bytes(response.read())
        duration = float(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(output),
        ], text=True))
        assert 2.4 <= duration <= 2.6
        source_frame = _frame(source, 0.75)
        rendered_frame = _frame(output, 0.75)
        red_source = sum(
            source_frame[index] > 100
            and source_frame[index] > source_frame[index + 1] * 1.5
            and source_frame[index] > source_frame[index + 2] * 1.5
            for index in range(0, len(source_frame), 3)
        )
        red_rendered = sum(
            rendered_frame[index] > 100
            and rendered_frame[index] > rendered_frame[index + 1] * 1.5
            and rendered_frame[index] > rendered_frame[index + 2] * 1.5
            for index in range(0, len(rendered_frame), 3)
        )
        assert red_rendered > red_source + 50

        chapter_source = tmp_path / "原创章节短片.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=0x14273b:s=320x180:r=12:d=3",
                "-vf", "drawbox=x=40:y=40:w=120:h=90:color=0xf0b54a:t=fill",
                "-an", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(chapter_source),
            ],
            check=True,
            capture_output=True,
        )
        chapter_subtitles = tmp_path / "原创章节字幕.srt"
        chapter_subtitles.write_text(
            "1\n00:00:00,000 --> 00:00:00,500\n第1章 开场\n\n"
            "2\n00:00:01,000 --> 00:00:01,750\n跨越切分点\n\n"
            "3\n00:00:01,500 --> 00:00:02,000\n第2章 正文\n\n"
            "4\n00:00:02,250 --> 00:00:02,750\n结束字幕\n",
            encoding="utf-8",
        )
        preview_webvtt = tmp_path / "浏览器预览.vtt"
        preview_webvtt.write_text(
            "WEBVTT\n\n00:00:00.500 --> 00:00:01.500\nWebVTT active cue\n",
            encoding="utf-8",
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(accept_downloads=True)
            page.goto(base, wait_until="domcontentloaded")
            page.locator("#videoFile").set_input_files(str(chapter_source))
            page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
            page.wait_for_function("() => document.querySelector('#projectSelect').value !== ''")
            chapter_video = page.locator("#projectSelect").input_value()
            page.locator("#regionBlurAdd").click()
            page.locator(".preview").scroll_into_view_if_needed()
            overlay = page.locator(".region-blur-overlay").bounding_box()
            assert overlay is not None
            page.mouse.move(overlay["x"] + 35, overlay["y"] + 30)
            page.mouse.down()
            page.mouse.move(overlay["x"] + 105, overlay["y"] + 85)
            page.mouse.up()
            page.wait_for_function("() => document.querySelectorAll('#regionBlurList .region-blur-card').length === 1")
            page.locator("#projectSelect").select_option(video["video"])
            page.locator("#loadProject").click()
            page.wait_for_function("() => document.querySelectorAll('#regionBlurList .region-blur-card').length === 0")
            page.wait_for_function(
                "videoKey => { const video = document.querySelector('#video'); "
                "return window.captionCutCropState.videoName === videoKey "
                "&& video.currentSrc.endsWith(`/media/${encodeURIComponent(videoKey)}`) "
                "&& video.readyState >= 2; }",
                arg=video["video"],
            )
            page.locator("#projectSelect").select_option(chapter_video)
            page.locator("#loadProject").click()
            page.wait_for_function("() => document.querySelectorAll('#regionBlurList .region-blur-card').length === 0")
            page.wait_for_function(
                "videoKey => { const video = document.querySelector('#video'); "
                "return window.captionCutCropState.videoName === videoKey "
                "&& video.currentSrc.endsWith(`/media/${encodeURIComponent(videoKey)}`) "
                "&& video.readyState >= 2; }",
                arg=chapter_video,
            )
            assert page.locator("#subtitleExportFormat").input_value() == "srt"
            page.locator("#subtitleFile").set_input_files(str(preview_webvtt))
            page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 1")
            page.locator("#video").evaluate("video => { video.currentTime = 0.9; }")
            page.wait_for_function(
                "() => document.querySelector('#captionPreview').textContent === 'WebVTT active cue'"
            )
            page.locator("#subtitleExportFormat").select_option("vtt")
            page.wait_for_function(
                "() => document.querySelector('#exportSrt').textContent.includes('WebVTT')"
            )
            with page.expect_download() as vtt_download:
                page.locator("#exportSrt").click()
            assert vtt_download.value.suggested_filename.endswith(".vtt")
            browser_vtt_export = tmp_path / vtt_download.value.suggested_filename
            vtt_download.value.save_as(browser_vtt_export)
            assert read_vtt(browser_vtt_export) == [SubtitleCue(0.5, 1.5, "WebVTT active cue")]
            page.locator("#subtitleExportFormat").select_option("srt")
            page.locator("#subtitleFile").set_input_files(str(chapter_subtitles))
            page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 4")
            with page.expect_response(
                lambda response: response.url.endswith("/api/subtitle-chapters/generate")
            ) as generated_response:
                page.locator("#generateChapters").click()
            generated = generated_response.value.json()
            assert generated["duration"] == 3
            assert generated["chapters"] == [
                {"name": "第1章 开场", "start": 0, "end": 1.5},
                {"name": "第2章 正文", "start": 1.5, "end": 3},
            ]
            chapter_data = json.loads(generated_response.value.request.post_data)
            points_generated = json_request(
                "/api/subtitle-chapters/generate",
                {**chapter_data, "markers": [{"start": 0}, {"start": 1.5}, {"start": 3}]},
            )
            assert points_generated["chapters"] == generated["chapters"]

            clips = [("开场复核", 0.25, 1.25), ("正文复核", 1.25, 2.75)]
            page.evaluate(
                """() => {
                  window.chapterPreviewStarts = [];
                  document.querySelector('#video').addEventListener('playing', () => {
                    window.chapterPreviewStarts.push(document.querySelector('#video').currentTime);
                  });
                }"""
            )
            for index, (name, start, end) in enumerate(clips):
                row = page.locator(".chapter-row").nth(index)
                row.get_by_role("textbox").fill(name)
                row.get_by_role("spinbutton").nth(0).fill(str(start))
                row.get_by_role("spinbutton").nth(1).fill(str(end))
                page.evaluate(
                    """() => {
                      window.chapterPreviewStarts = [];
                      document.querySelector('#video').pause();
                    }"""
                )
                row.get_by_role("button", name="预览片段").click()
                page.wait_for_function(
                    "end => { const video = document.querySelector('#video'); "
                    "return video.paused && Math.abs(video.currentTime - end) < 0.02; }",
                    arg=end,
                )
                assert page.evaluate(
                    """({ start, end }) => window.chapterPreviewStarts.some(
                      time => time >= start - 0.02 && time < end
                    )""",
                    {"start": start, "end": end},
                )
            assert page.locator("#video").evaluate("video => video.getVideoPlaybackQuality().totalVideoFrames") > 0
            page.get_by_role("button", name="第 2 个片段上移", exact=True).click()
            with page.expect_response(lambda response: response.url.endswith("/api/subtitle-chapters/export"), timeout=60_000) as export_response:
                page.locator("#exportChapters").click()
            assert export_response.value.status == 200
            exported = export_response.value.json()["files"]
            assert [(item["start"], item["end"]) for item in exported] == [(1.25, 2.75), (0.25, 1.25)]
            expected_subtitles = [
                [(0, 0.5, "跨越切分点"), (0.25, 0.75, "第2章 正文"), (1, 1.5, "结束字幕")],
                [(0, 0.25, "第1章 开场"), (0.75, 1, "跨越切分点")],
            ]
            expected_durations = [1.5, 1]
            export_expectations = zip(
                exported,
                ["正文复核", "开场复核"],
                expected_subtitles,
                expected_durations,
                strict=True,
            )
            for index, (item, name, expected_cues, expected_duration) in enumerate(export_expectations):
                assert name in item["name"]
                assert Path(item["name"]).with_suffix(".srt").name == item["subtitle_name"]
                row = page.locator(".chapter-export-item").nth(index)
                for label, filename in [("下载视频", item["name"]), ("下载对应字幕", item["subtitle_name"])]:
                    with page.expect_download() as downloaded:
                        row.get_by_role("link", name=label, exact=True).click()
                    assert downloaded.value.suggested_filename == filename
                    downloaded.value.save_as(tmp_path / filename)
                clip = tmp_path / item["name"]
                actual_duration = float(
                    subprocess.check_output(
                        [
                            "ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", str(clip),
                        ],
                        text=True,
                    )
                )
                assert abs(actual_duration - expected_duration) < 0.12
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-i", str(clip), "-f", "null", "-"],
                    check=True,
                    capture_output=True,
                )
                cues = parse_srt((tmp_path / item["subtitle_name"]).read_text(encoding="utf-8"))
                assert [(cue.start, cue.end, cue.text) for cue in cues] == expected_cues
            assert "已导出 2 个视频片段及对应字幕" in page.locator("#status").text_content()
            browser.close()
            print("原创 3 秒短片已完成逐段预览、重排和批量导出，2 个 MP4 均可解码，2 个 SRT 时间轴与内容匹配。")

        json_request(preset_path, method="DELETE")
        assert all(item["id"] != saved_preset["id"] for item in json_request("/api/style-presets")["presets"])
    finally:
        server.terminate()
        server.wait(timeout=10)
