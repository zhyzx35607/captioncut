import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import pytest

from captioncut.subtitles import parse_srt
from captioncut.subtitle_styles import normalize_style
from captioncut.web import _validate_subtitle_offset


def _frame(video: Path, second: float) -> bytes:
    return subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(second),
            "-i", str(video), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout


@pytest.mark.parametrize(
    ("field", "label"),
    [("segments", "主字幕"), ("secondary_segments", "第二语言字幕")],
)
@pytest.mark.parametrize("text", ["字幕", "", "   "])
def test_subtitle_offset_rejects_negative_starts_in_original_rows(field, label, text):
    rows = [
        {"start": 0.5, "end": 0.75, "text": "前一行"},
        {"start": 0.2, "end": 0.75, "text": text},
    ]
    data = {field: rows, "subtitle_mode": "primary"}

    with pytest.raises(ValueError, match=f"第 2 条{label}偏移后起点不能小于 0 秒"):
        _validate_subtitle_offset(data, -0.25)

    assert rows[1] == {"start": 0.2, "end": 0.75, "text": text}


@pytest.mark.parametrize("offset", [-0.25, 0, 0.5])
def test_subtitle_offset_accepts_nonnegative_starts_without_modifying_rows(offset):
    data = {
        "segments": [{"start": 0.25, "end": 0.75, "text": "Primary"}],
        "secondary_segments": [{"start": 0.5, "end": 1.0, "text": "Secondary"}],
    }
    original = json.dumps(data)

    _validate_subtitle_offset(data, offset)

    assert json.dumps(data) == original


def test_subtitle_offset_matches_frontend_floating_point_tolerance():
    data = {"segments": [{"start": 0.3, "end": 0.75, "text": "Primary"}]}

    _validate_subtitle_offset(data, -0.3000000005)

    with pytest.raises(ValueError, match="第 1 条主字幕偏移后起点不能小于 0 秒"):
        _validate_subtitle_offset(data, -0.300000002)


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

    def error_request(path, value):
        try:
            json_request(path, value)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)
        raise AssertionError(f"{path} 应拒绝会产生负起点的字幕偏移")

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
        negative_offset = {
            "video": video["video"],
            "segments": [{"start": 0.25, "end": 0.75, "text": "偏移字幕"}],
            "offset": -0.3,
        }
        for path in (
            "/api/subtitles/export",
            "/api/video/export",
            "/api/silence/export",
            "/api/subtitle-chapters/generate",
            "/api/subtitle-chapters/export",
            "/api/transcript-montage/export",
            "/api/quote-clips/export",
            "/api/crop/export",
            "/api/reframe/export",
        ):
            status, payload = error_request(path, {
                **negative_offset,
                "chapters": [{"name": "第一章", "start": 0, "end": 1}],
                "selected_indices": [0],
                "aspect_ratio": "9:16",
            })
            assert status == 400
            assert "第 1 条主字幕偏移后起点不能小于 0 秒" in payload["error"]

        hidden_secondary_offset = {
            "video": video["video"],
            "segments": [{"start": 0.3, "end": 0.75, "text": "Primary"}],
            "secondary_segments": [{"start": 0.2, "end": 0.75, "text": "Secondary"}],
            "subtitle_mode": "primary",
            "offset": -0.25,
        }
        status, payload = error_request("/api/video/export", hidden_secondary_offset)
        assert status == 400
        assert "第 1 条第二语言字幕偏移后起点不能小于 0 秒" in payload["error"]

        source_bytes = source.read_bytes()
        with request(video["url"], headers={"Range": "bytes=0-15"}) as response:
            assert response.status == 206
            assert response.read() == source_bytes[:16]
        with request(video["url"], headers={"Range": "bytes=-16"}) as response:
            assert response.status == 206
            assert response.read() == source_bytes[-16:]

        subtitles = upload(
            "/api/subtitles/import",
            "captions.srt",
            "application/x-subrip",
            b"1\n00:00:00,250 --> 00:00:01,750\nHTTP subtitle\n",
        )
        assert subtitles["segments"] == [{"start": 0.25, "end": 1.75, "text": "HTTP subtitle"}]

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
                "segments": reopened_project["segments"],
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
            page.locator("#projectSelect").select_option(chapter_video)
            page.locator("#loadProject").click()
            page.wait_for_function("() => document.querySelectorAll('#regionBlurList .region-blur-card').length === 0")
            page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
            page.evaluate("""() => {
              window.chapterControlHistory = [];
              const button = document.querySelector('#generateChapters');
              const snapshot = () => ({
                disabled: button.disabled, videoName, segmentCount: segments.length,
                chapterBusy, mode: chapterMode.value, selectedProject: projectSelect.value,
                status: document.querySelector('#status').textContent
              });
              window.chapterControlHistory.push(snapshot());
              new MutationObserver(() => window.chapterControlHistory.push(snapshot()))
                .observe(button, { attributes: true, attributeFilter: ['disabled'] });
            }""")
            page.locator("#subtitleFile").set_input_files(str(chapter_subtitles))
            page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 4")
            try:
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitle-chapters/generate"), timeout=4000
                ) as generated_response:
                    page.locator("#generateChapters").click(timeout=3000)
            except Exception:
                print("chapter state", page.evaluate("""() => ({
                  current: {
                    videoName, segmentCount: segments.length, chapterBusy,
                    mode: chapterMode.value, disabled: generateChaptersButton.disabled,
                    selectedProject: projectSelect.value,
                    status: document.querySelector('#status').textContent
                  }, history: window.chapterControlHistory
                })"""))
                raise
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
