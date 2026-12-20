#!/usr/bin/env python3
"""Exercise browser search, highlight montage, and full-video export delivery."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))

VIDEO_DURATION = 3.0
FRAME_WIDTH = 320
FRAME_HEIGHT = 180
INITIAL_MONTAGE_PROMPT = "先导入视频和字幕，再勾选想保留的句子。"
COMMANDS: list[dict[str, Any]] = []
TIMECODE_PATTERN = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> "
    r"(\d{2}):(\d{2}):(\d{2}),(\d{3})$"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sanitize_report_paths(value: Any, evidence: Path) -> Any:
    if isinstance(value, str):
        return value.replace(str(evidence), "<evidence>").replace(str(ROOT), "<repo>")
    if isinstance(value, list):
        return [sanitize_report_paths(item, evidence) for item in value]
    if isinstance(value, dict):
        return {
            key: sanitize_report_paths(item, evidence)
            for key, item in value.items()
        }
    return value


def run(command: list[str], *, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    COMMANDS.append(
        {
            "command": command,
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    )
    if result.returncode:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def available_port() -> int:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        return int(port_socket.getsockname()[1])


def create_test_video(output: Path) -> None:
    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=red:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d=1",
            "-f",
            "lavfi",
            "-i",
            f"color=c=green:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d=1",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0,format=yuv420p[v]",
            "-map",
            "[v]",
            "-map",
            "3:a",
            "-t",
            f"{VIDEO_DURATION:g}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )


def parse_srt_independently(path: Path) -> list[tuple[float, float, str]]:
    content = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    cues: list[tuple[float, float, str]] = []

    def seconds(hours: str, minutes: str, whole_seconds: str, milliseconds: str) -> float:
        return (
            int(hours) * 3600
            + int(minutes) * 60
            + int(whole_seconds)
            + int(milliseconds) / 1000
        )

    for block in re.split(r"\n\s*\n", content):
        lines = block.splitlines()
        require(len(lines) >= 3 and lines[0].strip().isdigit(), f"SRT 区块格式无效：{block!r}")
        match = TIMECODE_PATTERN.fullmatch(lines[1].strip())
        require(match is not None, f"SRT 时间范围格式无效：{lines[1]!r}")
        values = match.groups()
        start = seconds(*values[:4])
        end = seconds(*values[4:])
        text = "\n".join(lines[2:])
        require(end > start and bool(text.strip()), f"SRT 字幕内容无效：{block!r}")
        cues.append((start, end, text))
    return cues


def probe_video(path: Path) -> dict[str, Any]:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ]
    )
    metadata = json.loads(result.stdout)
    streams = metadata.get("streams", [])
    stream_types = {stream.get("codec_type") for stream in streams}
    require("video" in stream_types, f"{path} 缺少视频流：{metadata}")
    require("audio" in stream_types, f"{path} 缺少音频流：{metadata}")
    duration = float(metadata["format"]["duration"])
    return {"streams": streams, "format": metadata.get("format", {}), "duration": duration}


def assert_cue_times(path: Path, expected: list[tuple[float, float, str]], duration: float) -> None:
    cues = parse_srt_independently(path)
    require(len(cues) == len(expected), f"{path} 字幕条数错误：{cues}")
    previous_start = -1.0
    for actual, (start, end, text) in zip(cues, expected, strict=True):
        require(
            abs(actual[0] - start) < 0.01
            and abs(actual[1] - end) < 0.01
            and actual[2] == text,
            f"{path} 字幕时间或文本不符，预期 {(start, end, text)}，实际 {actual}",
        )
        require(actual[0] >= 0, f"{path} 包含负时间字幕：{actual}")
        require(actual[0] >= previous_start, f"{path} 字幕时间顺序错误：{cues}")
        require(actual[1] <= duration + 0.05, f"{path} 字幕超出视频时长：{actual}")
        previous_start = actual[0]


def decode_dominant_color(path: Path, timestamp: float) -> str:
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-ss",
        f"{timestamp:.3f}",
        "-frames:v",
        "1",
        "-vf",
        "scale=1:1:flags=area",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    result = subprocess.run(command, check=False, capture_output=True, timeout=30)
    COMMANDS.append(
        {
            "command": command,
            "returncode": result.returncode,
            "stdout": f"<{len(result.stdout)} raw bytes>",
            "stderr": result.stderr.decode("utf-8", errors="replace").strip(),
        }
    )
    require(result.returncode == 0, f"FFmpeg 解码帧失败：{result.stderr.decode(errors='replace')}")
    require(len(result.stdout) == 3, f"FFmpeg 应返回 1 个 RGB 像素，实际 {len(result.stdout)} 字节")
    red, green, blue = result.stdout
    return max(((red, "red"), (green, "green"), (blue, "blue")))[1]


def assert_frame_colors(path: Path, samples: list[tuple[float, str]]) -> list[dict[str, Any]]:
    checked: list[dict[str, Any]] = []
    for timestamp, expected in samples:
        actual = decode_dominant_color(path, timestamp)
        require(
            actual == expected,
            f"{path} 在 {timestamp:.3f} 秒应为 {expected} 场景，实际主色为 {actual}",
        )
        checked.append({"time": timestamp, "expected": expected, "actual": actual})
    return checked


def wait_for_server(server: subprocess.Popen[bytes], base_url: str) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"CaptionCut Web 服务提前退出，退出码 {server.returncode}")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.05)
    raise RuntimeError("CaptionCut Web 服务在 20 秒内未能启动")


def set_video_time(page: Any, timestamp: float) -> None:
    page.locator("#video").evaluate(
        "(video, time) => { video.pause(); video.currentTime = time; }", timestamp
    )
    page.wait_for_function(
        "time => { const video = document.querySelector('#video'); "
        "return video && !video.seeking && Math.abs(video.currentTime - time) < 0.12; }",
        arg=timestamp,
        timeout=10_000,
    )


def stop_server(server: subprocess.Popen[bytes]) -> None:
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def run_browser_flow(
    source: Path,
    subtitles: Path,
    work_dir: Path,
    evidence: Path,
) -> dict[str, Any]:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("网页验收需要已安装的 Python Playwright 包") from error

    workspace = work_dir / "web-workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    log_path = evidence / "server.log"
    server_log = log_path.open("w", encoding="utf-8")
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "captioncut",
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workspace",
            str(workspace),
        ],
        cwd=ROOT,
        env=environment,
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    results: dict[str, Any] = {"base_url": base_url, "server_log": str(log_path)}
    network_events: list[dict[str, Any]] = []
    console_events: list[dict[str, str]] = []
    page_errors: list[str] = []
    http_5xx: list[dict[str, Any]] = []
    failed_requests: list[dict[str, str]] = []

    def record_request(request: Any) -> None:
        network_events.append(
            {
                "event": "request",
                "method": request.method,
                "url": request.url,
                "resource_type": request.resource_type,
                "post_data": request.post_data,
            }
        )

    def record_response(response: Any) -> None:
        content_type = response.headers.get("content-type", "")
        record: dict[str, Any] = {
            "event": "response",
            "method": response.request.method,
            "url": response.url,
            "status": response.status,
            "content_type": content_type,
        }
        if response.status >= 500:
            http_5xx.append(record.copy())
        network_events.append(record)

    def record_console(message: Any) -> None:
        console_events.append({"type": message.type, "text": message.text})

    def record_failed_request(request: Any) -> None:
        failed_requests.append(
            {
                "method": request.method,
                "url": request.url,
                "failure": str(request.failure),
            }
        )

    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(
                    accept_downloads=True,
                    viewport={"width": 1440, "height": 1100},
                )
                page.on("request", record_request)
                page.on("response", record_response)
                page.on("console", record_console)
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on("requestfailed", record_failed_request)
                page.set_default_timeout(15_000)
                page.goto(base_url, wait_until="domcontentloaded")
                require(page.locator("#montageExport").is_disabled(), "初始精华导出按钮应禁用")
                require(page.locator("#exportVideo").is_disabled(), "初始带字幕视频导出按钮应禁用")
                require(page.locator("#montagePreRoll").is_disabled(), "视频导入前前置时长应禁用")
                require(page.locator("#montagePostRoll").is_disabled(), "视频导入前后置时长应禁用")

                page.locator("#videoFile").set_input_files(str(source))
                page.wait_for_function(
                    "() => { const video = document.querySelector('#video'); "
                    "return video && video.readyState >= 2 && video.videoWidth > 0; }",
                    timeout=20_000,
                )
                page.wait_for_function(
                    "() => document.querySelector('#status').textContent.includes('已导入 source.mp4')"
                )
                require(not page.locator("#exportVideo").is_disabled(), "导入视频后应可导出完整视频")
                page.screenshot(path=str(evidence / "01-video-uploaded.png"), full_page=True)

                page.locator("#subtitleFile").set_input_files(str(subtitles))
                expect(page.locator("#segments .segment")).to_have_count(3)
                require(
                    page.locator("#montageExport").is_disabled(),
                    "尚未勾选片段时精华导出应保持禁用",
                )
                page.screenshot(path=str(evidence / "02-subtitles-imported.png"), full_page=True)

                search_input = page.locator("#captionSearchInput")
                search_input.fill("保留")
                expect(page.locator("#captionSearchStatus")).to_have_text("命中 2 条字幕。")
                search_results = page.locator(".caption-search-result")
                expect(search_results).to_have_count(2)
                require(not page.locator("#captionSearchPrevious").is_disabled(), "搜索上一条应启用")
                require(not page.locator("#captionSearchNext").is_disabled(), "搜索下一条应启用")
                search_results.nth(0).click()
                page.wait_for_function(
                    "() => Math.abs(document.querySelector('#video').currentTime - 0.4) < 0.12"
                )
                page.locator("#captionSearchNext").click()
                page.wait_for_function(
                    "() => Math.abs(document.querySelector('#video').currentTime - 2.3) < 0.12"
                )
                page.locator("#captionSearchPrevious").click()
                page.wait_for_function(
                    "() => Math.abs(document.querySelector('#video').currentTime - 0.4) < 0.12"
                )
                results["search"] = {
                    "status": page.locator("#captionSearchStatus").inner_text(),
                    "indices": [int(search_results.nth(index).get_attribute("data-index")) for index in range(2)],
                    "seek_times": [0.4, 2.3, 0.4],
                }

                choices = page.locator(".montage-select input")
                expect(choices).to_have_count(3)
                choices.nth(2).check()
                choices.nth(0).check()
                choices.nth(0).uncheck()
                expect(page.locator("#montageSelected li")).to_have_count(1)
                expect(page.locator("#montageSelected li").nth(0)).to_contain_text("蓝色保留")
                choices.nth(0).check()
                page.locator("#montagePreRoll").fill("0.2")
                page.locator("#montagePostRoll").fill("0.2")
                require(
                    not page.locator("#montageExport").is_disabled(),
                    "勾选片段后应启用精华导出",
                )
                selected = page.locator("#montageSelected li")
                expect(selected).to_have_count(2)
                require(
                    selected.nth(0).inner_text().startswith("#1 · 0.40–0.80 秒 · 红色保留"),
                    "精华预览列表的第一条未按源视频时间排序",
                )
                require(
                    selected.nth(1).inner_text().startswith("#3 · 2.30–2.60 秒 · 蓝色保留"),
                    "精华预览列表的第二条未按源视频时间排序",
                )
                expect(page.locator("#montageSummary")).to_have_text(
                    "已选 2 条字幕，按原视频顺序排列；合并后共 2 段，预计总时长 1.50 秒。"
                )
                page.screenshot(path=str(evidence / "03-montage-selected.png"), full_page=True)

                with page.expect_response(
                    lambda response: response.url.endswith("/api/transcript-montage/export")
                    and response.request.method == "POST",
                    timeout=60_000,
                ) as montage_response:
                    page.locator("#montageExport").click()
                response = montage_response.value
                require(response.status == 200, f"精华导出返回 HTTP {response.status}")
                payload = response.request.post_data_json
                require(payload["selected_indices"] == [2, 0], f"精华选中索引错误：{payload}")
                require(
                    payload["pre_roll"] == payload["post_roll"] == 0.2,
                    f"精华前后保留时长错误：{payload}",
                )
                require(payload["offset"] == 0, f"精华字幕偏移应为零：{payload}")
                expect(page.locator("#montageSummary")).to_contain_text("导出完成：2 段")
                montage_results = page.locator("#montageResults")
                video_link = montage_results.get_by_role("link", name="下载精华视频")
                subtitle_link = montage_results.get_by_role("link", name="下载对应 SRT")
                with page.expect_download(timeout=60_000) as download_info:
                    video_link.click()
                montage_video = evidence / "highlight-montage.mp4"
                download_info.value.save_as(montage_video)
                with page.expect_download(timeout=60_000) as download_info:
                    subtitle_link.click()
                montage_subtitle = evidence / "highlight-montage.srt"
                download_info.value.save_as(montage_subtitle)
                page.screenshot(path=str(evidence / "04-montage-downloaded.png"), full_page=True)

                montage_probe = probe_video(montage_video)
                require(
                    abs(montage_probe["duration"] - 1.5) <= 0.12,
                    f"精华视频时长错误：{montage_probe['duration']:.3f} 秒",
                )
                red_start = max(0.0, 0.4 - 0.2)
                red_end = min(VIDEO_DURATION, 0.8 + 0.2)
                blue_start = max(0.0, 2.3 - 0.2)
                blue_end = min(VIDEO_DURATION, 2.6 + 0.2)
                blue_join_offset = (red_end - red_start) + (2.3 - blue_start)
                montage_expected_cues = [
                    (0.4 - red_start, 0.8 - red_start, "红色保留"),
                    (
                        blue_join_offset,
                        (red_end - red_start) + (2.6 - blue_start),
                        "蓝色保留",
                    ),
                ]
                assert_cue_times(
                    montage_subtitle,
                    montage_expected_cues,
                    montage_probe["duration"],
                )
                montage_frames = assert_frame_colors(
                    montage_video,
                    [
                        ((red_end - red_start) / 2, "red"),
                        (red_end - red_start - 0.08, "red"),
                        (red_end - red_start + 0.08, "blue"),
                        ((red_end - red_start) + (blue_end - blue_start) / 2, "blue"),
                    ],
                )

                choices.nth(0).uncheck()
                choices.nth(2).uncheck()
                expect(page.locator("#montageSelected li")).to_have_count(0)
                expect(page.locator("#montageSummary")).to_have_text(INITIAL_MONTAGE_PROMPT)
                require(page.locator("#montageExport").is_disabled(), "清除勾选后精华导出应禁用")
                require(not montage_results.locator("a").count(), "清除勾选后应清除旧的导出链接")
                page.screenshot(path=str(evidence / "05-empty-selection-feedback.png"), full_page=True)

                choices.nth(2).check()
                expect(page.locator("#montageSelected li")).to_have_count(1)
                expect(page.locator("#montageSelected li").nth(0)).to_contain_text("蓝色保留")
                expect(page.locator("#montageSummary")).to_have_text(
                    "已选 1 条字幕，按原视频顺序排列；合并后共 1 段，预计总时长 0.70 秒。"
                )
                with page.expect_response(
                    lambda single_response: single_response.url.endswith(
                        "/api/transcript-montage/export"
                    )
                    and single_response.request.method == "POST",
                    timeout=60_000,
                ) as single_response_info:
                    page.locator("#montageExport").click()
                single_response = single_response_info.value
                require(single_response.status == 200, "单条精华导出失败")
                single_payload = single_response.request.post_data_json
                require(single_payload["selected_indices"] == [2], f"单条索引错误：{single_payload}")
                expect(page.locator("#montageSummary")).to_contain_text("导出完成：1 段")
                single_results = page.locator("#montageResults")
                with page.expect_download(timeout=60_000) as download_info:
                    single_results.get_by_role("link", name=re.compile("下载精华视频")).click()
                single_video = evidence / "single-blue-segment.mp4"
                download_info.value.save_as(single_video)
                with page.expect_download(timeout=60_000) as download_info:
                    single_results.get_by_role("link", name=re.compile("下载对应 SRT")).click()
                single_subtitle = evidence / "single-blue-segment.srt"
                download_info.value.save_as(single_subtitle)
                page.screenshot(path=str(evidence / "06-single-segment-export.png"), full_page=True)
                single_probe = probe_video(single_video)
                require(
                    abs(single_probe["duration"] - (blue_end - blue_start)) <= 0.12,
                    f"单片段视频时长错误：{single_probe['duration']:.3f} 秒",
                )
                single_expected_cue = (2.3 - blue_start, 2.6 - blue_start, "蓝色保留")
                assert_cue_times(single_subtitle, [single_expected_cue], single_probe["duration"])
                single_frames = assert_frame_colors(single_video, [(0.35, "blue")])

                with page.expect_download(timeout=90_000) as burn_download:
                    page.locator("#exportVideo").click()
                burn_video = evidence / "full-video-with-subtitles.mp4"
                burn_download.value.save_as(burn_video)
                expect(page.locator("#status")).to_contain_text("带字幕视频已导出")
                page.screenshot(path=str(evidence / "07-burn-export-downloaded.png"), full_page=True)
                burn_probe = probe_video(burn_video)
                require(
                    abs(burn_probe["duration"] - VIDEO_DURATION) <= 0.12,
                    f"带字幕完整视频时长错误：{burn_probe['duration']:.3f} 秒",
                )
                require(not page_errors, f"浏览器 pageerror：{page_errors}")
                require(
                    not [event for event in console_events if event["type"] == "error"],
                    f"浏览器 console.error：{console_events}",
                )
                require(not http_5xx, f"浏览器收到 HTTP 5xx：{http_5xx}")
                require(not failed_requests, f"浏览器请求失败：{failed_requests}")

                results["montage"] = {
                    "request": payload,
                    "video": str(montage_video),
                    "subtitle": str(montage_subtitle),
                    "probe": montage_probe,
                    "cues": [
                        {"start": start, "end": end, "text": text}
                        for start, end, text in parse_srt_independently(montage_subtitle)
                    ],
                    "frame_checks": montage_frames,
                    "single_segment_request": single_payload,
                    "single_segment_video": str(single_video),
                    "single_segment_subtitle": str(single_subtitle),
                    "single_segment_probe": single_probe,
                    "single_segment_cues": [
                        {"start": start, "end": end, "text": text}
                        for start, end, text in parse_srt_independently(single_subtitle)
                    ],
                    "single_segment_frame_checks": single_frames,
                }
                results["burned_video"] = {"path": str(burn_video), "probe": burn_probe}
                results["browser_telemetry"] = {
                    "network_log": str(evidence / "browser-network.jsonl"),
                    "console_log": str(evidence / "browser-console.json"),
                    "request_count": sum(event["event"] == "request" for event in network_events),
                    "response_count": sum(event["event"] == "response" for event in network_events),
                    "page_errors": page_errors,
                    "http_5xx": http_5xx,
                    "failed_requests": failed_requests,
                    "console_errors": [
                        event for event in console_events if event["type"] == "error"
                    ],
                }
            finally:
                browser.close()
    finally:
        stop_server(server)
        server_log.close()
        (evidence / "browser-network.jsonl").write_text(
            "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in network_events),
            encoding="utf-8",
        )
        (evidence / "browser-console.json").write_text(
            json.dumps(
                {
                    "console": console_events,
                    "page_errors": page_errors,
                    "http_5xx": http_5xx,
                    "failed_requests": failed_requests,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return results


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="截图、下载产物、日志和 JSON 摘要的保存目录（默认在 TMPDIR 下创建）",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="保留生成输入和服务工作区（否则在烟测结束时清理）",
    )
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中")
    if arguments.output_dir is None:
        evidence = Path(tempfile.mkdtemp(prefix="captioncut-web-highlight-reel-evidence-")).resolve()
    else:
        evidence = arguments.output_dir.expanduser().resolve()
        evidence.mkdir(parents=True, exist_ok=True)
    source = evidence / "source.mp4"
    subtitles = evidence / "source.srt"
    create_test_video(source)
    subtitles.write_text(
        "1\n00:00:00,400 --> 00:00:00,800\n红色保留\n\n"
        "2\n00:00:01,300 --> 00:00:01,700\n绿色未选\n\n"
        "3\n00:00:02,300 --> 00:00:02,600\n蓝色保留\n",
        encoding="utf-8",
    )
    source_probe = probe_video(source)
    require(
        abs(source_probe["duration"] - VIDEO_DURATION) <= 0.12,
        f"生成输入视频时长错误：{source_probe['duration']:.3f} 秒",
    )

    if arguments.keep:
        work_dir = Path(tempfile.mkdtemp(prefix="web-highlight-reel-work-", dir=evidence))
        browser_results = run_browser_flow(source, subtitles, work_dir, evidence)
        kept_work_dir: str | None = str(work_dir)
    else:
        with tempfile.TemporaryDirectory(prefix="captioncut-web-highlight-reel-") as temporary:
            browser_results = run_browser_flow(source, subtitles, Path(temporary), evidence)
        kept_work_dir = None

    report_path = evidence / "web-highlight-reel-delivery.json"
    report = {
        "source": {"path": str(source), "srt": str(subtitles), "probe": source_probe},
        "browser": browser_results,
        "kept_work_dir": kept_work_dir,
        "screenshots": [
            str(evidence / "01-video-uploaded.png"),
            str(evidence / "02-subtitles-imported.png"),
            str(evidence / "03-montage-selected.png"),
            str(evidence / "04-montage-downloaded.png"),
            str(evidence / "05-empty-selection-feedback.png"),
            str(evidence / "06-single-segment-export.png"),
            str(evidence / "07-burn-export-downloaded.png"),
        ],
        "browser_logs": {
            "network": str(evidence / "browser-network.jsonl"),
            "console": str(evidence / "browser-console.json"),
        },
        "commands": COMMANDS,
    }
    safe_report = sanitize_report_paths(report, evidence)
    report_path.write_text(
        json.dumps(safe_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("网页精华合集与带字幕视频导出烟测通过。")
    print(f"证据目录：{evidence}")
    print(f"验收摘要：{report_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
