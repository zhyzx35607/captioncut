#!/usr/bin/env python3
"""通过正式网页验证精华合集的可选中文字幕烧录，保留全部验收产物。"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from smoke_web_highlight_reel_delivery import (
    COMMANDS,
    ROOT,
    SOURCE_ROOT,
    assert_cue_times,
    available_port,
    probe_video,
    require,
    run,
    stop_server,
    wait_for_server,
)

WIDTH = 640
HEIGHT = 360
FRAME_RATE = 30
SOURCE_DURATION = 6.0
MONTAGE_DURATION = 3.2
SUBTITLE_POSITION_Y = 80
RED_TEXT = "红色保留，中文字幕"
BLUE_TEXT = "蓝色保留，拼接正确"
EXPECTED_CUES = [(0.3, 1.3, RED_TEXT), (1.9, 2.9, BLUE_TEXT)]
BOUNDARY_SAMPLE_OFFSET = 3 / FRAME_RATE
PREVIEW_TIME = (EXPECTED_CUES[0][0] + EXPECTED_CUES[0][1]) / 2
SUBTITLE_ROI_TOP = round(HEIGHT * SUBTITLE_POSITION_Y / 100) - 48
SUBTITLE_ROI_BOTTOM = round(HEIGHT * SUBTITLE_POSITION_Y / 100) + 49
FRAME_SAMPLES = [
    (0.1, "red", False),
    (0.3 - BOUNDARY_SAMPLE_OFFSET, "red", False),
    (0.3 + BOUNDARY_SAMPLE_OFFSET, "red", True),
    (0.8, "red", True),
    (1.3 - BOUNDARY_SAMPLE_OFFSET, "red", True),
    (1.3 + BOUNDARY_SAMPLE_OFFSET, "red", False),
    (1.7, "blue", False),
    (1.9 - BOUNDARY_SAMPLE_OFFSET, "blue", False),
    (1.9 + BOUNDARY_SAMPLE_OFFSET, "blue", True),
    (2.4, "blue", True),
    (2.9 - BOUNDARY_SAMPLE_OFFSET, "blue", True),
    (2.9 + BOUNDARY_SAMPLE_OFFSET, "blue", False),
    (3.1, "blue", False),
]


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_binary(command: list[str]) -> bytes:
    result = subprocess.run(command, capture_output=True, check=False, timeout=60)
    stderr = result.stderr.decode("utf-8", errors="replace")
    COMMANDS.append({
        "command": command,
        "returncode": result.returncode,
        "stdout": f"<{len(result.stdout)} binary bytes>",
        "stderr": stderr,
    })
    require(result.returncode == 0, f"命令执行失败：{' '.join(command)}\n{stderr}")
    return result.stdout


def create_inputs(source: Path, subtitles: Path) -> None:
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for color in ("0x8B1835", "0x176839", "0x183A9A"):
        command.extend([
            "-f", "lavfi", "-i", f"color=c={color}:s={WIDTH}x{HEIGHT}:r=30:d=2",
        ])
    for frequency in (440, 880, 1320):
        command.extend([
            "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000:duration=2",
        ])
    command.extend([
        "-filter_complex", "[0:v][3:a][1:v][4:a][2:v][5:a]concat=n=3:v=1:a=1[v][a]",
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        str(source),
    ])
    run(command)
    subtitles.write_text(
        f"1\n00:00:00,600 --> 00:00:01,600\n{RED_TEXT}\n\n"
        "2\n00:00:02,400 --> 00:00:03,400\n绿色跳过，不应导出\n\n"
        f"3\n00:00:04,400 --> 00:00:05,400\n{BLUE_TEXT}\n",
        encoding="utf-8",
    )


def find_font(requested: Path | None) -> Path:
    if requested is not None:
        font = requested.expanduser().resolve()
        require(font.is_file(), f"中文字体文件不存在：{font}")
        return font
    if shutil.which("fc-match"):
        font = Path(run(["fc-match", "-f", "%{file}", "Noto Sans CJK SC"]).stdout.strip())
        if font.is_file():
            return font.resolve()
    for candidate in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "C:/Windows/Fonts/msyh.ttc",
    ):
        if Path(candidate).is_file():
            return Path(candidate).resolve()
    raise RuntimeError("没有可用中文字体；请用 --font-path 指定已安装的本机中文字体文件")


def find_browser(playwright: Any, requested: Path | None) -> Path:
    if requested is not None:
        executable = requested.expanduser().resolve()
        require(executable.is_file(), f"浏览器程序不存在：{executable}")
        return executable
    expected = Path(playwright.chromium.executable_path)
    if expected.is_file():
        return expected
    cache = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache/ms-playwright"))
    candidates = sorted(cache.glob("chromium-*/chrome-linux*/chrome"), reverse=True)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    for name in ("chromium", "chromium-browser", "google-chrome"):
        executable_name = shutil.which(name)
        if executable_name:
            return Path(executable_name)
    raise RuntimeError("未找到已安装的 Chromium；请用 --browser-executable 指定路径，脚本不会下载浏览器")


@contextmanager
def browser_environment(results: dict[str, Any]) -> Iterator[dict[str, str]]:
    environment = os.environ.copy()
    temporary_directory = Path(tempfile.gettempdir()).resolve()
    descriptor = None
    try:
        if Path("/proc/self/fd").is_dir():
            descriptor = os.open(temporary_directory, os.O_RDONLY)
            environment["TMPDIR"] = f"/proc/{os.getpid()}/fd/{descriptor}"
        results["browser_temporary_directory"] = str(temporary_directory)
        results["browser_tmpdir"] = environment.get("TMPDIR", str(temporary_directory))
        yield environment
    finally:
        if descriptor is not None:
            os.close(descriptor)


def decode_frame(path: Path, output: Path, timestamp: float | None = None) -> bytes:
    command = ["ffmpeg", "-y", "-v", "error"]
    if timestamp is not None:
        command.extend(["-ss", f"{timestamp:.3f}"])
    command.extend(["-i", str(path), "-frames:v", "1", str(output)])
    run(command)
    raw = run_binary([
        "ffmpeg", "-v", "error", "-i", str(output), "-frames:v", "1",
        "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    require(len(raw) == WIDTH * HEIGHT * 3, f"样帧大小不符：{output}，共 {len(raw)} 字节")
    return raw


def frame_statistics(raw: bytes) -> dict[str, Any]:
    upper = raw[: WIDTH * (HEIGHT // 2) * 3]
    means = [sum(upper[channel::3]) / (len(upper) // 3) for channel in range(3)]
    bright = sum(
        red > 180 and green > 180 and blue > 180
        for red, green, blue in zip(raw[0::3], raw[1::3], raw[2::3], strict=True)
    )
    return {
        "dominant_color": ("red", "green", "blue")[means.index(max(means))],
        "upper_mean_rgb": means,
        "bright_pixels": bright,
    }


def compare_regions(original: bytes, burned: bytes) -> dict[str, float | int]:
    delta = sum(abs(left - right) for left, right in zip(original, burned, strict=True))
    changed_pixels = sum(
        max(abs(left[channel] - right[channel]) for channel in range(3)) > 40
        for left, right in zip(
            zip(original[0::3], original[1::3], original[2::3], strict=True),
            zip(burned[0::3], burned[1::3], burned[2::3], strict=True),
            strict=True,
        )
    )
    return {"mean_absolute_rgb_difference": delta / len(original), "changed_pixels": changed_pixels}


def bright_pixel_count(raw: bytes, top: int = 0, bottom: int = HEIGHT) -> int:
    row_bytes = WIDTH * 3
    region = raw[top * row_bytes:bottom * row_bytes]
    return sum(
        red > 180 and green > 180 and blue > 180
        for red, green, blue in zip(region[0::3], region[1::3], region[2::3], strict=True)
    )


def validate_frames(original: Path, burned: Path, evidence: Path) -> list[dict[str, Any]]:
    results = []
    for timestamp, color, visible in FRAME_SAMPLES:
        original_png = evidence / "frames" / f"original-{timestamp:.2f}s.png"
        burned_png = evidence / "frames" / f"burned-{timestamp:.2f}s.png"
        original_raw = decode_frame(original, original_png, timestamp)
        burned_raw = decode_frame(burned, burned_png, timestamp)
        original_stats = frame_statistics(original_raw)
        burned_stats = frame_statistics(burned_raw)
        require(original_stats["dominant_color"] == color, f"原版 {timestamp} 秒的片段顺序错误")
        require(burned_stats["dominant_color"] == color, f"烧录版 {timestamp} 秒的片段顺序错误")
        require(original_stats["bright_pixels"] < 10, f"原版 {timestamp} 秒意外包含白色字幕")
        comparison = compare_regions(original_raw, burned_raw)
        if visible:
            roi_start = SUBTITLE_ROI_TOP * WIDTH * 3
            roi_end = SUBTITLE_ROI_BOTTOM * WIDTH * 3
            subtitle_comparison = compare_regions(original_raw[roi_start:roi_end], burned_raw[roi_start:roi_end])
            outside_original = original_raw[:roi_start] + original_raw[roi_end:]
            outside_burned = burned_raw[:roi_start] + burned_raw[roi_end:]
            outside_comparison = compare_regions(outside_original, outside_burned)
            subtitle_bright_pixels = bright_pixel_count(
                burned_raw, SUBTITLE_ROI_TOP, SUBTITLE_ROI_BOTTOM,
            )
            require(subtitle_bright_pixels > 200, f"烧录版 {timestamp} 秒字幕 ROI 内未见白色中文字幕")
            require(subtitle_comparison["changed_pixels"] > 300, f"烧录版 {timestamp} 秒字幕 ROI 与原版没有明显像素差异")
            require(
                outside_comparison["mean_absolute_rgb_difference"] < 3,
                f"烧录版 {timestamp} 秒字幕 ROI 外与原版差异过大：{outside_comparison}",
            )
        else:
            require(burned_stats["bright_pixels"] < 20, f"烧录版 {timestamp} 秒的无字幕间隔出现字幕")
            require(
                comparison["mean_absolute_rgb_difference"] < 3,
                f"无字幕间隔 {timestamp} 秒与原版差异过大：{comparison['mean_absolute_rgb_difference']}",
            )
        results.append({
            "time": timestamp,
            "expected_color": color,
            "expected_visible_caption": visible,
            "original": {"path": str(original_png), **original_stats},
            "burned": {"path": str(burned_png), **burned_stats},
            **comparison,
            **({"subtitle_roi": subtitle_comparison, "outside_subtitle_roi": outside_comparison} if visible else {}),
        })
    return results


def validate_video(path: Path, evidence: Path) -> dict[str, Any]:
    metadata = probe_video(path)
    require(abs(metadata["duration"] - MONTAGE_DURATION) < 0.15, f"合集时长错误：{metadata}")
    videos = [stream for stream in metadata["streams"] if stream["codec_type"] == "video"]
    require(len(videos) == 1, f"应有且只有一条视频流：{path}")
    require(videos[0]["width"] == WIDTH and videos[0]["height"] == HEIGHT, f"视频尺寸改变：{path}")
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])
    audio = evidence / "audio" / f"{path.stem}.wav"
    run([
        "ffmpeg", "-y", "-v", "error", "-i", str(path), "-map", "0:a:0",
        "-ac", "1", "-c:a", "pcm_s16le", str(audio),
    ])
    with wave.open(str(audio), "rb") as decoded:
        sample_rate = decoded.getframerate()
        samples = array.array("h", decoded.readframes(decoded.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    require(bool(samples), f"音轨解码后为空：{path}")
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768
    require(rms > 0.01, f"合集音轨静音或损坏：{path}，RMS={rms}")
    frequencies = []
    for timestamp, expected in ((0.8, 440), (2.4, 1320)):
        section = samples[int((timestamp - 0.1) * sample_rate): int((timestamp + 0.1) * sample_rate)]
        crossings = sum(left <= 0 < right for left, right in zip(section[:-1], section[1:], strict=True))
        frequency = crossings * sample_rate / len(section)
        require(abs(frequency - expected) < 25, f"{path} 音轨顺序或内容错误：{frequency} Hz，应为 {expected}")
        frequencies.append({"time": timestamp, "expected_hz": expected, "actual_hz": frequency})
    metadata["audio_check"] = {
        "path": str(audio), "rms": rms, "sample_rate": sample_rate,
        "decoded_duration": len(samples) / sample_rate, "frequencies": frequencies,
    }
    write_json(evidence / "probes" / f"{path.stem}.json", metadata)
    return metadata


def assert_payload(payload: dict[str, Any], *, burned: bool | None, font: Path) -> None:
    require(payload.get("selected_indices") == [2, 0], f"请求应保留逆序勾选记录：{payload}")
    require(abs(payload.get("pre_roll", -1) - 0.3) < 0.001, "请求前置保留时长错误")
    require(abs(payload.get("post_roll", -1) - 0.3) < 0.001, "请求后置保留时长错误")
    if burned is not None:
        require(payload.get("burn_subtitles") is burned, f"烧录选项未以布尔值 {burned} 发送")
    if burned is not False:
        require(payload.get("font_path") == str(font), "请求未包含所选本机字体路径")
        style = payload.get("style", {})
        require(style.get("font_size") == 32, f"烧录请求未使用当前字号：{style}")
        require(str(style.get("color")).upper() == "#FFFFFF", f"烧录请求未使用白色文字：{style}")


def download_result(page: Any, artifact: dict[str, str], evidence: Path) -> Path:
    links = [
        link for link in page.locator("#montageResults a").all()
        if link.get_attribute("href") == artifact["url"]
    ]
    require(len(links) == 1, f"正式导出区域缺少唯一下载链接：{artifact}")
    with page.expect_download(timeout=60_000) as download_info:
        links[0].click()
    download = download_info.value
    require(download.failure() is None, f"浏览器下载失败：{download.failure()}")
    require(Path(download.suggested_filename).name == download.suggested_filename, "下载文件名不安全")
    destination = evidence / "downloads" / download.suggested_filename
    require(not destination.exists(), f"下载不应覆盖已有产物：{destination}")
    download.save_as(str(destination))
    require(destination.stat().st_size > 0, f"下载产物为空：{destination}")
    return destination


def run_browser_flow(
    source: Path, subtitles: Path, font: Path, evidence: Path,
    requested_browser: Path | None, results: dict[str, Any],
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("此真实网页烟测需要已安装的 Python Playwright 包") from error

    workspace = evidence / "web-workspace"
    workspace.mkdir()
    base_url = f"http://127.0.0.1:{available_port()}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        value for value in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if value
    )
    command = [
        sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
        "--port", base_url.rsplit(":", 1)[1], "--workspace", str(workspace),
    ]
    network: list[dict[str, Any]] = []
    console: list[dict[str, str]] = []
    page_errors: list[str] = []
    failed_requests: list[dict[str, Any]] = []
    real_ffmpeg = shutil.which("ffmpeg")
    require(real_ffmpeg is not None, "找不到 FFmpeg，无法记录烧录字体诊断")
    ffmpeg_stderr = evidence / "ffmpeg-stderr.log"
    wrapper_directory = evidence / "tools"
    wrapper_directory.mkdir()
    ffmpeg_wrapper = wrapper_directory / "ffmpeg"
    ffmpeg_wrapper.write_text(
        "#!/usr/bin/env python3\n"
        "import subprocess\n"
        "import sys\n"
        f"result = subprocess.run([{str(real_ffmpeg)!r}, *sys.argv[1:]], stderr=subprocess.PIPE)\n"
        f"with open({str(ffmpeg_stderr)!r}, 'ab') as log:\n"
        "    log.write(result.stderr)\n"
        "sys.stderr.buffer.write(result.stderr)\n"
        "sys.stderr.buffer.flush()\n"
        "raise SystemExit(result.returncode)\n",
        encoding="utf-8",
    )
    ffmpeg_wrapper.chmod(0o755)
    environment["PATH"] = str(wrapper_directory) + os.pathsep + environment.get("PATH", "")
    results["ffmpeg_stderr_log"] = str(ffmpeg_stderr)

    def record_request(request: Any) -> None:
        event = {"event": "request", "method": request.method, "url": request.url}
        if "application/json" in request.headers.get("content-type", ""):
            event["body"] = request.post_data_json
        network.append(event)

    def record_response(response: Any) -> None:
        network.append({
            "event": "response", "url": response.url, "status": response.status,
            "resource_type": response.request.resource_type,
        })

    results.update({"base_url": base_url, "workspace": str(workspace), "server_command": command})
    with (evidence / "server.log").open("w", encoding="utf-8") as server_log:
        server = subprocess.Popen(
            command, cwd=ROOT, env=environment, stdout=server_log, stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(server, base_url)
            with browser_environment(results) as browser_env, sync_playwright() as playwright:
                executable = find_browser(playwright, requested_browser)
                results["browser_executable"] = str(executable)
                browser = playwright.chromium.launch(executable_path=str(executable), env=browser_env)
                results["browser_version"] = browser.version
                context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 1100})
                context.tracing.start(screenshots=True, snapshots=True, sources=True)
                page = context.new_page()
                page.on("request", record_request)
                page.on("response", record_response)
                page.on("console", lambda message: console.append({"type": message.type, "text": message.text}))
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on("requestfailed", lambda request: failed_requests.append({
                    "url": request.url, "failure": str(request.failure), "resource_type": request.resource_type,
                }))
                page.set_default_timeout(20_000)
                try:
                    page.goto(base_url, wait_until="domcontentloaded")
                    expect(page.locator("#montageBurnSubtitles")).not_to_be_checked()
                    require(page.locator("#montageExport").is_disabled(), "导入前应禁用精华导出")
                    with page.expect_response(lambda response: response.url.endswith("/api/upload")) as upload_info:
                        page.locator("#videoFile").set_input_files(str(source))
                    upload = upload_info.value.json()
                    uploaded_source = workspace / "uploads" / upload["video"]
                    require(uploaded_source.is_file(), f"未找到正式上传输入：{uploaded_source}")
                    uploaded_hash = sha256(uploaded_source)
                    require(uploaded_hash == sha256(source), "网页上传改变了源视频字节")
                    page.wait_for_function(
                        "() => { const video = document.querySelector('#video'); "
                        "return video && video.readyState >= 2 && video.videoWidth === 640; }",
                    )
                    page.locator("#subtitleFile").set_input_files(str(subtitles))
                    expect(page.locator("#segments .segment")).to_have_count(3)
                    choices = page.locator(".montage-select input")
                    expect(choices).to_have_count(3)
                    choices.nth(2).check()
                    choices.nth(0).check()
                    page.locator("#montagePreRoll").fill("0.3")
                    page.locator("#montagePostRoll").fill("0.3")
                    selected = page.locator("#montageSelected li")
                    expect(selected).to_have_count(2)
                    expect(selected.nth(0)).to_contain_text(RED_TEXT)
                    expect(selected.nth(1)).to_contain_text(BLUE_TEXT)
                    expect(page.locator("#montageSummary")).to_contain_text("3.20")
                    page.screenshot(path=str(evidence / "screenshots" / "01-selection-default-off.png"), full_page=True)

                    page.locator("#styleFontFamily").fill("Noto Sans CJK SC")
                    page.locator("#styleFontSize").fill("32")
                    page.locator("#stylePositionY").evaluate(
                        f"input => {{ input.value = '{SUBTITLE_POSITION_Y}'; input.dispatchEvent(new Event('input', {{bubbles: true}})); }}",
                    )
                    page.locator("#montageBurnSubtitles").check()
                    page.locator("#montageFontPath").fill(str(font))
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/transcript-montage/preview"),
                        timeout=120_000,
                    ) as preview_info:
                        page.locator("#montageBurnPreview").click()
                    preview_response = preview_info.value
                    preview_payload = preview_response.request.post_data_json
                    preview_result = preview_response.json()
                    write_json(evidence / "preview-request.json", preview_payload)
                    write_json(evidence / "preview-response.json", preview_result)
                    require(preview_response.ok, f"烧录预览失败：{preview_result}")
                    assert_payload(preview_payload, burned=None, font=font)
                    require(preview_result.get("text") == RED_TEXT, f"预览没有使用时间顺序首条字幕：{preview_result}")
                    preview_time = float(preview_result["time"])
                    require(
                        abs(preview_time - PREVIEW_TIME) < 0.001 and preview_time < MONTAGE_DURATION,
                        f"预览时间应是首条导出字幕中点 {PREVIEW_TIME:.3f} 秒且位于合集内：{preview_result}",
                    )
                    preview_image = page.locator("#montageBurnPreviewImage")
                    expect(preview_image).to_be_visible()
                    page.wait_for_function(
                        "() => { const image = document.querySelector('#montageBurnPreviewImage'); "
                        "return image && image.complete && image.naturalWidth > 0; }",
                    )
                    preview_download = context.request.get(base_url + preview_result["preview"]["url"])
                    require(preview_download.ok, "无法下载网页实际展示的烧录预览图")
                    preview_path = evidence / ("burn-preview" + Path(preview_result["preview"]["name"]).suffix)
                    preview_path.write_bytes(preview_download.body())
                    results["preview"] = {"path": str(preview_path), "response": preview_result}
                    page.screenshot(path=str(evidence / "screenshots" / "02-burn-preview.png"), full_page=True)
                    preview_image.screenshot(path=str(evidence / "screenshots" / "03-preview-image.png"))

                    with page.expect_response(
                        lambda response: response.url.endswith("/api/transcript-montage/export"),
                        timeout=120_000,
                    ) as export_info:
                        page.locator("#montageExport").click()
                    export_response = export_info.value
                    payload = export_response.request.post_data_json
                    exported = export_response.json()
                    write_json(evidence / "burned-export-request.json", payload)
                    write_json(evidence / "burned-export-response.json", exported)
                    require(export_response.ok, f"烧录精华导出失败：{exported}")
                    assert_payload(payload, burned=True, font=font)
                    require("burned_video" in exported, f"缺少额外烧录版下载：{exported}")
                    require(abs(exported["duration"] - MONTAGE_DURATION) < 0.001, "导出计划时长错误")
                    require(exported["subtitle_count"] == 2, "未选的中间字幕被导出")
                    plan = [(item["start"], item["end"], item["output_start"]) for item in exported["segments"]]
                    expected_plan = [(0.3, 1.9, 0.0), (4.1, 5.7, 1.6)]
                    require(len(plan) == 2, f"非连续选段被错误合并：{plan}")
                    require(all(
                        abs(actual - expected) < 0.001
                        for actual_row, expected_row in zip(plan, expected_plan, strict=True)
                        for actual, expected in zip(actual_row, expected_row, strict=True)
                    ), f"导出计划未按时间顺序重排：{plan}")
                    expect(page.locator("#montageResults a")).to_have_count(3)
                    paths = {key: download_result(page, exported[key], evidence) for key in ("video", "burned_video", "subtitle")}
                    require(paths["video"] != paths["burned_video"], "烧录版覆盖了原版精华视频")
                    assert_cue_times(paths["subtitle"], EXPECTED_CUES, MONTAGE_DURATION)
                    results["burned_export"] = {"response": exported, "paths": {key: str(path) for key, path in paths.items()}}
                    page.screenshot(path=str(evidence / "screenshots" / "04-burned-export-downloads.png"), full_page=True)
                    first_hashes = {str(path): sha256(path) for path in paths.values()}

                    page.locator("#montageBurnSubtitles").uncheck()
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/transcript-montage/export"),
                        timeout=120_000,
                    ) as plain_info:
                        page.locator("#montageExport").click()
                    plain_response = plain_info.value
                    plain_payload = plain_response.request.post_data_json
                    plain_result = plain_response.json()
                    write_json(evidence / "unchecked-export-request.json", plain_payload)
                    write_json(evidence / "unchecked-export-response.json", plain_result)
                    require(plain_response.ok, f"未勾选烧录的兼容导出失败：{plain_result}")
                    assert_payload(plain_payload, burned=False, font=font)
                    require(not plain_result.get("burned_video"), "取消烧录后不应额外导出烧录版")
                    expect(page.locator("#montageResults a")).to_have_count(2)
                    plain_paths = {key: download_result(page, plain_result[key], evidence) for key in ("video", "subtitle")}
                    assert_cue_times(plain_paths["subtitle"], EXPECTED_CUES, MONTAGE_DURATION)
                    results["unchecked_export"] = {"response": plain_result, "paths": {key: str(path) for key, path in plain_paths.items()}}
                    page.screenshot(path=str(evidence / "screenshots" / "05-unchecked-export-downloads.png"), full_page=True)
                    require(all(sha256(Path(path)) == digest for path, digest in first_hashes.items()), "再次导出覆盖了先前下载产物")
                    for key in ("video", "burned_video", "subtitle"):
                        response = context.request.get(base_url + exported[key]["url"])
                        require(response.ok, f"再次导出后原有下载链接失效：{key}")
                        require(hashlib.sha256(response.body()).hexdigest() == sha256(paths[key]), f"再次导出覆盖了服务器已有产物：{key}")
                    results["uploaded_source"] = {
                        "path": str(uploaded_source), "before": uploaded_hash, "after": sha256(uploaded_source),
                    }
                    require(sha256(uploaded_source) == uploaded_hash, "烧录或预览修改了服务器上传原视频")
                    console_errors = [event for event in console if event["type"] == "error"]
                    require(not console_errors, f"浏览器控制台报告错误：{console_errors}")
                    require(not page_errors, f"网页发生 JavaScript 异常：{page_errors}")
                    http_errors = [
                        event for event in network
                        if event.get("event") == "response"
                        and event.get("resource_type") != "media"
                        and 400 <= event.get("status", 0) < 600
                    ]
                    require(not http_errors, f"非媒体网页请求出现 HTTP 错误：{http_errors}")
                    unexpected_failures = [
                        failure for failure in failed_requests
                        if not (failure["resource_type"] == "media" and "ERR_ABORTED" in failure["failure"])
                    ]
                    require(not unexpected_failures, f"网页请求失败：{unexpected_failures}")
                except Exception:
                    try:
                        page.screenshot(path=str(evidence / "screenshots" / "failure.png"), full_page=True, timeout=5000)
                    except Exception:
                        pass
                    raise
                finally:
                    try:
                        context.tracing.stop(path=str(evidence / "browser-trace.zip"))
                    finally:
                        browser.close()
        finally:
            stop_server(server)
            (evidence / "browser-network.jsonl").write_text(
                "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in network), encoding="utf-8",
            )
            write_json(evidence / "browser-console.json", {
                "console": console, "page_errors": page_errors, "failed_requests": failed_requests,
            })


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="保存输入、下载、样帧、截图和日志的全新目录；默认在 TMPDIR 创建并保留")
    parser.add_argument("--font-path", type=Path, help="本机中文字体文件；默认通过 fontconfig 查找 Noto CJK")
    parser.add_argument("--browser-executable", type=Path, help="已安装的 Chromium；默认自动查找缓存，不下载浏览器")
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    evidence = (
        arguments.output_dir.expanduser().resolve() if arguments.output_dir is not None
        else Path(tempfile.mkdtemp(prefix="captioncut-burned-subtitle-export-")).resolve()
    )
    evidence.mkdir(parents=True, exist_ok=True)
    require(not any(evidence.iterdir()), f"请使用全新的空验收目录，避免覆盖已有文件：{evidence}")
    report: dict[str, Any] = {"status": "failed", "evidence": str(evidence), "browser": {}}
    source = evidence / "inputs" / "source.mp4"
    subtitles = evidence / "inputs" / "source.srt"
    before: dict[str, str] = {}
    COMMANDS.clear()
    try:
        for directory in ("inputs", "downloads", "screenshots", "frames", "audio", "probes"):
            (evidence / directory).mkdir()
        for binary in ("ffmpeg", "ffprobe"):
            require(shutil.which(binary) is not None, f"找不到 {binary}，请先安装 FFmpeg")
        font = find_font(arguments.font_path)
        report["font"] = {"path": str(font), "sha256": sha256(font)}
        create_inputs(source, subtitles)
        before = {str(path): sha256(path) for path in (source, subtitles)}
        source_probe = probe_video(source)
        require(abs(source_probe["duration"] - SOURCE_DURATION) < 0.1, "生成的测试视频时长错误")
        report["source"] = {"video": str(source), "subtitle": str(subtitles), "probe": source_probe}
        run_browser_flow(source, subtitles, font, evidence, arguments.browser_executable, report["browser"])
        exported = report["browser"]["burned_export"]["paths"]
        original = Path(exported["video"])
        burned = Path(exported["burned_video"])
        unchecked = Path(report["browser"]["unchecked_export"]["paths"]["video"])
        report["videos"] = {
            "original": validate_video(original, evidence),
            "burned": validate_video(burned, evidence),
            "unchecked": validate_video(unchecked, evidence),
        }
        require(
            abs(report["videos"]["original"]["duration"] - report["videos"]["burned"]["duration"]) < 0.08,
            "烧录改变了精华视频时长",
        )
        report["frame_comparisons"] = validate_frames(original, burned, evidence)
        report["unchecked_frames"] = []
        for timestamp, color, _visible in FRAME_SAMPLES:
            output = evidence / "frames" / f"unchecked-{timestamp:.2f}s.png"
            statistics = frame_statistics(decode_frame(unchecked, output, timestamp))
            require(statistics["dominant_color"] == color, "未勾选烧录时片段顺序发生改变")
            require(statistics["bright_pixels"] < 10, "未勾选烧录时字幕仍被压入画面")
            report["unchecked_frames"].append({"time": timestamp, "path": str(output), **statistics})
        preview = Path(report["browser"]["preview"]["path"])
        preview_stats = frame_statistics(decode_frame(preview, evidence / "frames" / "burn-preview.png"))
        require(
            bright_pixel_count(
                decode_frame(preview, evidence / "frames" / "burn-preview-check.png"),
                SUBTITLE_ROI_TOP,
                SUBTITLE_ROI_BOTTOM,
            ) > 200,
            "正式网页烧录预览的字幕 ROI 内没有可见的白色中文字幕",
        )
        report["preview_frame"] = preview_stats
        font_logs = "\n".join(
            (evidence / name).read_text(encoding="utf-8", errors="replace")
            for name in ("server.log", "ffmpeg-stderr.log")
            if (evidence / name).is_file()
        )
        require("failed to find any fallback" not in font_logs.lower(), "字幕烧录存在字体缺字警告")
        require(all(sha256(Path(path)) == digest for path, digest in before.items()), "预览或导出修改了源视频或源字幕")
        report["status"] = "passed"
    except Exception as error:
        report["error"] = str(error)
        report["traceback"] = traceback.format_exc()
        raise
    finally:
        report["input_hashes"] = {
            path: {"before": digest, "after": sha256(Path(path)) if Path(path).exists() else None}
            for path, digest in before.items()
        }
        report["commands"] = COMMANDS
        write_json(evidence / "summary.json", report)
        print(f"验收产物：{evidence}", flush=True)
        print(f"验收摘要：{evidence / 'summary.json'}", flush=True)
    print("字幕精华烧录网页烟测通过：预览、真实下载、重排字幕、声音、字幕出现/消失与原始输入保护均符合预期。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
