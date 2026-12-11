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

import pytest
from captioncut.subtitle_styles import normalize_style


ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "examples" / "vertical_reframe" / "sample.mp4"
SUBTITLES = ROOT / "examples" / "vertical_reframe" / "sample.srt"


def _start_server(port: int, workspace: Path) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
    )
    return subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(workspace),
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _wait_for_server(server: subprocess.Popen, base_url: str) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if server.poll() is not None:
            pytest.fail("CaptionCut server exited before becoming ready")
        try:
            with urllib.request.urlopen(base_url, timeout=0.5):
                return
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    pytest.fail("CaptionCut server did not become ready")


def _stop_server(server: subprocess.Popen) -> None:
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def _json_get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.load(response)


def _probe(path: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,width,height:format=duration", "-of", "json", str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _caption_pixels(path: Path, style: dict) -> bytes:
    size = style["font_size"]
    top = round(720 * style["position_y"] / 100) - size
    return subprocess.run(
        [
            "ffmpeg", "-v", "error", "-ss", "1", "-i", str(path),
            "-vf", f"crop=iw:{size * 2}:0:{top}", "-frames:v", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout


def _color_count(pixels: bytes, color: tuple[int, ...], tolerance: int = 25) -> int:
    return sum(
        all(abs(actual - expected) <= tolerance for actual, expected in zip(pixel, color))
        for pixel in zip(pixels[::3], pixels[1::3], pixels[2::3])
    )


def _blended_background_count(
    rendered: bytes,
    original: bytes,
    color: tuple[int, ...],
    opacity: float,
) -> int:
    rendered_pixels = zip(rendered[::3], rendered[1::3], rendered[2::3])
    original_pixels = zip(original[::3], original[1::3], original[2::3])
    count = 0
    for rendered_pixel, original_pixel in zip(rendered_pixels, original_pixels):
        expected = tuple(
            round(background * opacity + source * (1 - opacity))
            for background, source in zip(color, original_pixel)
        )
        if all(abs(actual - blended) <= 18 for actual, blended in zip(rendered_pixel, expected)):
            count += 1
    return count


def test_browser_applies_two_presets_and_exports_real_sample_video(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    workspace = tmp_path / "workspace"
    server = _start_server(port, workspace)
    try:
        _wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(accept_downloads=True)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#videoFile").set_input_files(str(VIDEO))
            page.wait_for_function("() => window.captionCutCropState?.videoName")
            page.wait_for_function("() => document.querySelector('#video').videoWidth === 1280")
            page.locator("#subtitleFile").set_input_files(str(SUBTITLES))
            page.wait_for_function("() => document.querySelectorAll('#segments .segment').length === 2")
            original_fields = page.locator("#segments input[type=number], #segments textarea").evaluate_all(
                "elements => elements.map(element => element.value)"
            )
            styles = _json_get(f"{base_url}/api/caption-styles")["styles"]
            assert {style["id"] for style in styles} == {"classic", "yellow", "soft-box", "solid-box"}
            soft_box = next(style["style"] for style in styles if style["id"] == "soft-box")
            page.locator("#captionStyleSelect").select_option("soft-box")
            ui_style_fields = page.evaluate(
                "() => Object.keys(window.captionCutCropState.subtitleStyle())"
            )
            preview_style = {key: soft_box[key] for key in ui_style_fields}
            page.wait_for_function(
                "expected => Object.entries(expected).every(([key, value]) => "
                "window.captionCutCropState.subtitleStyle()[key] === value)",
                arg=preview_style,
            )
            assert page.locator("#captionFontFamilies option").count() >= 3
            assert page.locator("#captionPreview").evaluate(
                "element => element.style.backgroundColor"
            ) != "transparent"
            assert page.locator("#segments input[type=number], #segments textarea").evaluate_all(
                "elements => elements.map(element => element.value)"
            ) == original_fields
            page.locator("#projectName").fill("双预设真实视频导出验证")

            presets_to_export = [
                (
                    "黄金描边",
                    {
                        "font_family": "Noto Sans CJK SC",
                        "font_size": 36,
                        "color": "#FFE600",
                        "outline_color": "#101010",
                        "outline_width": 3,
                        "background_color": "#000000",
                        "background_opacity": 0,
                        "position_x": 50,
                        "position_y": 88,
                    },
                ),
                (
                    "青色底框",
                    {
                        "font_family": "Noto Sans CJK SC",
                        "font_size": 44,
                        "color": "#FF00CC",
                        "outline_color": "#172030",
                        "outline_width": 1.5,
                        "background_color": "#123456",
                        "background_opacity": 55,
                        "position_x": 46,
                        "position_y": 82,
                    },
                ),
            ]

            def edit_style(style: dict) -> None:
                controls = {
                    "font_family": "#styleFontFamily",
                    "font_size": "#styleFontSize",
                    "outline_width": "#styleOutlineWidth",
                }
                for key, selector in controls.items():
                    page.locator(selector).fill(str(style[key]))
                for key, selector in (
                    ("background_opacity", "#styleBackgroundOpacity"),
                    ("position_x", "#stylePositionX"),
                    ("position_y", "#stylePositionY"),
                ):
                    page.locator(selector).evaluate(
                        "(element, value) => { element.value = value; "
                        "element.dispatchEvent(new Event('input', {bubbles:true})); }",
                        str(style[key]),
                    )
                for key, selector in (
                    ("color", "#styleColor"),
                    ("outline_color", "#styleOutlineColor"),
                    ("background_color", "#styleBackgroundColor"),
                ):
                    page.locator(selector).evaluate(
                        "(element, color) => { element.value = color; "
                        "element.dispatchEvent(new Event('input', {bubbles:true})); }",
                        style[key],
                    )
                page.wait_for_function(
                    "expected => JSON.stringify(window.captionCutCropState.subtitleStyle()) "
                    "=== JSON.stringify(expected)",
                    arg=style,
                )

            for preset_name, expected_style in presets_to_export:
                edit_style(expected_style)
                page.once("dialog", lambda dialog, name=preset_name: dialog.accept(name))
                page.locator("#savePreset").click()
                page.locator("#presetSelect option").filter(has_text=preset_name).wait_for(state="attached")

            video_key = page.evaluate("() => window.captionCutCropState.videoName")
            project_url = f"{base_url}/api/project?video={video_key}"
            original_project_style = normalize_style(presets_to_export[-1][1])
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                project = _json_get(project_url)
                if project["name"] == "双预设真实视频导出验证" and project["style"] == original_project_style:
                    break
                time.sleep(0.1)
            assert project["name"] == "双预设真实视频导出验证"
            assert project["style"] == original_project_style
            assert project["segments"] == [
                {"start": 0.5, "end": 3.5, "text": "拖动取景框，让黄色人物留在画面中"},
                {"start": 4, "end": 7.5, "text": "红色与青色边缘标记横屏两侧"},
            ]
            presets = _json_get(f"{base_url}/api/style-presets")["presets"]
            assert all(
                any(
                    item["name"] == name and item["style"] == normalize_style(style)
                    for item in presets
                )
                for name, style in presets_to_export
            )

            _stop_server(server)
            server = _start_server(port, workspace)
            _wait_for_server(server, base_url)
            page.goto(base_url, wait_until="domcontentloaded")
            page.wait_for_function(
                "() => [...document.querySelector('#projectSelect').options]"
                ".some(option => option.textContent === '双预设真实视频导出验证')"
            )
            page.locator("#projectSelect").select_option(video_key)
            page.locator("#loadProject").click()
            page.wait_for_function(
                "() => document.querySelector('#status').textContent.includes('已打开项目')"
            )
            assert page.locator("#segments .segment textarea").count() == 2

            page.locator("#video").evaluate("video => { video.currentTime = 1; }")
            page.wait_for_function(
                "() => document.querySelector('#captionPreview').textContent "
                "=== '拖动取景框，让黄色人物留在画面中'"
            )
            export_styles = [
                ("半透明底板", preview_style, "soft-box"),
                ("青色底框", presets_to_export[1][1], "青色底框"),
            ]
            for index, (style_name, expected_style, selected_style) in enumerate(
                export_styles, start=1
            ):
                page.locator("#styleFontSize").fill("24")
                page.wait_for_function("() => window.captionCutCropState.subtitleStyle().font_size === 24")
                if selected_style == "soft-box":
                    page.locator("#captionStyleSelect").select_option(selected_style)
                else:
                    page.locator("#presetSelect").select_option(label=selected_style)
                    page.locator("#applyPreset").click()
                page.wait_for_function(
                    "expected => JSON.stringify(window.captionCutCropState.subtitleStyle()) "
                    "=== JSON.stringify(expected)",
                    arg=expected_style,
                )

                preview = page.evaluate("""() => {
                  const video = document.querySelector('#video');
                  const style = window.captionCutCropState.subtitleStyle();
                  const caption = document.querySelector('#captionPreview');
                  const rendered = getComputedStyle(caption);
                  return {
                    state: style,
                    text: caption.textContent,
                    fontFamily: rendered.fontFamily,
                    fontSize: parseFloat(rendered.fontSize),
                    color: rendered.color,
                    stroke: caption.style.webkitTextStroke,
                    backgroundColor: caption.style.backgroundColor,
                    padding: caption.style.padding,
                    left: caption.style.left,
                    top: caption.style.top,
                    scale: video.clientWidth / video.videoWidth
                  };
                }""")
                assert preview["state"] == expected_style
                assert preview["text"] == project["segments"][0]["text"]
                assert expected_style["font_family"] in preview["fontFamily"]
                assert preview["fontSize"] == pytest.approx(
                    expected_style["font_size"] * preview["scale"], abs=0.001
                )
                red, green, blue = (
                    int(expected_style["color"][offset:offset + 2], 16)
                    for offset in (1, 3, 5)
                )
                assert preview["color"] == f"rgb({red}, {green}, {blue})"
                stroke_width, stroke_color = preview["stroke"].split("px ", 1)
                assert float(stroke_width) == pytest.approx(
                    expected_style["outline_width"] * preview["scale"], abs=0.001
                )
                outline_channels = [
                    int(expected_style["outline_color"][offset:offset + 2], 16)
                    for offset in (1, 3, 5)
                ]
                assert stroke_color == (
                    f"rgb({outline_channels[0]}, {outline_channels[1]}, "
                    f"{outline_channels[2]})"
                )
                if expected_style["background_opacity"]:
                    background_channels = [
                        int(expected_style["background_color"][offset:offset + 2], 16)
                        for offset in (1, 3, 5)
                    ]
                    opacity = expected_style["background_opacity"] / 100
                    assert preview["backgroundColor"] == (
                        f"rgba({background_channels[0]}, {background_channels[1]}, "
                        f"{background_channels[2]}, {opacity})"
                    )
                    vertical_padding, horizontal_padding = preview["padding"].split()
                    assert float(vertical_padding.removesuffix("px")) == pytest.approx(
                        4 * preview["scale"], abs=0.001
                    )
                    assert float(horizontal_padding.removesuffix("px")) == pytest.approx(
                        10 * preview["scale"], abs=0.001
                    )
                else:
                    assert preview["backgroundColor"] == "transparent"
                    assert preview["padding"] == "0px"
                assert preview["left"] == f"{expected_style['position_x']}%"
                assert preview["top"] == f"{expected_style['position_y']}%"

                with page.expect_response(
                    lambda response: response.url.endswith("/api/video/export")
                    and response.request.method == "POST",
                    timeout=60_000,
                ) as export_response:
                    with page.expect_download(timeout=60_000) as download_info:
                        page.locator("#exportVideo").click()
                assert export_response.value.status == 200
                export_payload = json.loads(export_response.value.request.post_data or "{}")
                assert export_payload["style"] == expected_style
                assert export_payload["segments"] == project["segments"]
                downloaded = tmp_path / f"sample-preset-{index}.mp4"
                download_info.value.save_as(downloaded)

                metadata = _probe(downloaded)
                video_stream = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
                assert (video_stream["width"], video_stream["height"]) == (1280, 720)
                assert float(metadata["format"]["duration"]) == pytest.approx(8, abs=0.15)
                assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
                frame = _caption_pixels(downloaded, expected_style)
                original_frame = _caption_pixels(VIDEO, expected_style)
                color = tuple(int(expected_style["color"][offset:offset + 2], 16) for offset in (1, 3, 5))
                assert _color_count(frame, color) > _color_count(original_frame, color) + 100
                if expected_style["background_opacity"]:
                    opacity = expected_style["background_opacity"] / 100
                    background_color = tuple(
                        int(expected_style["background_color"][offset:offset + 2], 16)
                        for offset in (1, 3, 5)
                    )
                    assert _blended_background_count(
                        frame, original_frame, background_color, opacity
                    ) > 500
                assert "带字幕视频已导出" in page.locator("#status").text_content()
                print(
                    f"{style_name}: preview and export style matched; exported "
                    f"{downloaded.stat().st_size} bytes, "
                    f"{video_stream['width']}x{video_stream['height']} MP4, "
                    f"{float(metadata['format']['duration']):.2f}s with audio."
                )
    finally:
        if server.poll() is None:
            _stop_server(server)
