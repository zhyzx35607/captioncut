#!/usr/bin/env python3
"""实跑字幕精华 CLI 与网页，并保存可审查的媒体证据。"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_CUES = [
    (0.5, 1.5, "第一段：选择蓝色画面与低音片段。"),
    (1.4, 2.4, "第二段：与上一段重叠，应合并导出。"),
    (4.0, 4.6, "第三段：这是未选择的间隔字幕。"),
    (7.0, 7.8, "第四段：选择橙色画面与高音片段。"),
]
PADDING = 0.3
EXPECTED_SEGMENTS = [(0.2, 2.7), (6.7, 8.1)]
EXPECTED_DURATION = 3.9
EXPECTED_RETIMED = [
    (0.3, 1.3, SOURCE_CUES[0][2]),
    (1.2, 2.2, SOURCE_CUES[1][2]),
    (2.8, 3.6, SOURCE_CUES[3][2]),
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def record(log_path: Path, message: str) -> None:
    message = message.replace(str(log_path.parent), "$OUTPUT_DIR")
    message = message.replace(str(PROJECT_ROOT), "$PROJECT_ROOT")
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(message.rstrip() + "\n")


def run(
    command: list[str],
    *,
    environment: dict[str, str],
    log_path: Path,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    record(log_path, f"$ {' '.join(command)}")
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=environment,
    )
    record(log_path, f"exit={result.returncode}")
    if result.stdout.strip():
        record(log_path, f"stdout:\n{result.stdout.strip()}")
    if result.stderr.strip():
        record(log_path, f"stderr:\n{result.stderr.strip()}")
    if result.returncode:
        raise RuntimeError(
            f"命令失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def run_binary(
    command: list[str],
    *,
    environment: dict[str, str],
    log_path: Path,
    timeout: int = 180,
) -> bytes:
    record(log_path, f"$ {' '.join(command)}")
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        timeout=timeout,
        env=environment,
    )
    stderr = result.stderr.decode("utf-8", errors="replace")
    record(log_path, f"exit={result.returncode}")
    if stderr.strip():
        record(log_path, f"stderr:\n{stderr.strip()}")
    if result.returncode:
        raise RuntimeError(
            f"命令失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stderr:\n{stderr}"
        )
    return result.stdout


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_source_subtitles(path: Path) -> None:
    def timecode(seconds: float) -> str:
        milliseconds = round(seconds * 1000)
        hours, remainder = divmod(milliseconds, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        whole_seconds, milliseconds = divmod(remainder, 1000)
        return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{milliseconds:03d}"

    blocks = [
        f"{index}\n{timecode(start)} --> {timecode(end)}\n{text}"
        for index, (start, end, text) in enumerate(SOURCE_CUES, 1)
    ]
    path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def make_source_video(path: Path, environment: dict[str, str], log_path: Path) -> None:
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    colors = ("0x1b3452", "0x357a48", "0xb75b24", "0x643c91")
    frequencies = (330, 440, 660, 880)
    for color in colors:
        command.extend(
            ["-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=25:d=3"]
        )
    for frequency in frequencies:
        command.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={frequency}:sample_rate=48000:duration=3",
            ]
        )
    video_inputs = "".join(f"[{index}:v]" for index in range(4))
    audio_inputs = "".join(f"[{index}:a]" for index in range(4, 8))
    command.extend(
        [
            "-filter_complex",
            f"{video_inputs}concat=n=4:v=1:a=0[v];"
            f"{audio_inputs}concat=n=4:v=0:a=1[a]",
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "22",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(path),
        ]
    )
    run(command, environment=environment, log_path=log_path)


def probe_video(path: Path, environment: dict[str, str], log_path: Path) -> dict[str, object]:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ],
        environment=environment,
        log_path=log_path,
    )
    metadata = json.loads(result.stdout)
    streams = metadata.get("streams", [])
    video_streams = [item for item in streams if item.get("codec_type") == "video"]
    require(len(video_streams) == 1, f"{path.name} 应包含一个视频流：{metadata}")
    require(any(item.get("codec_type") == "audio" for item in streams), f"{path.name} 缺少音轨")
    run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"],
        environment=environment,
        log_path=log_path,
    )
    return metadata


def assert_duration(
    path: Path,
    expected: float,
    environment: dict[str, str],
    log_path: Path,
) -> None:
    metadata = probe_video(path, environment, log_path)
    actual = float(metadata["format"]["duration"])
    require(abs(actual - expected) <= 0.12, f"{path.name} 时长 {actual:.3f} 秒，预期 {expected:.3f}")
    record(log_path, f"验证 {path.name}：时长 {actual:.3f} 秒，含音视频且可完整解码。")


def frame_rgb(
    path: Path,
    timestamp: float,
    environment: dict[str, str],
    log_path: Path,
) -> tuple[int, int, int]:
    result = run_binary(
        [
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
            "crop=2:2:iw/2-1:ih/2-1,scale=1:1:flags=area,format=rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        environment=environment,
        log_path=log_path,
    )
    require(len(result) == 3, f"无法读取 {path.name} 的采样画面")
    return tuple(result)  # type: ignore[return-value]


def color_distance(left: tuple[int, int, int], right: tuple[int, int, int]) -> float:
    return math.sqrt(sum((first - second) ** 2 for first, second in zip(left, right)))


def dominant_tone(
    path: Path,
    timestamp: float,
    environment: dict[str, str],
    log_path: Path,
) -> int:
    sample_rate = 8000
    result = run_binary(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-ss",
            f"{timestamp:.3f}",
            "-t",
            "0.35",
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "-",
        ],
        environment=environment,
        log_path=log_path,
    )
    samples = [item[0] for item in struct.iter_unpack("<h", result)]
    require(len(samples) > 1000, f"{path.name} 的音频采样不足")
    windowed = [
        sample * (0.5 - 0.5 * math.cos(2 * math.pi * index / (len(samples) - 1)))
        for index, sample in enumerate(samples)
    ]

    def magnitude(frequency: int) -> float:
        real = sum(
            sample * math.cos(2 * math.pi * frequency * index / sample_rate)
            for index, sample in enumerate(windowed)
        )
        imaginary = sum(
            sample * math.sin(2 * math.pi * frequency * index / sample_rate)
            for index, sample in enumerate(windowed)
        )
        return math.hypot(real, imaginary)

    return max((330, 440, 660, 880), key=magnitude)


def assert_distinct_media(
    source: Path,
    output: Path,
    environment: dict[str, str],
    log_path: Path,
    *,
    first_output_time: float = 0.8,
    second_output_time: float = 3.0,
) -> None:
    first_actual = frame_rgb(output, first_output_time, environment, log_path)
    first_expected = frame_rgb(source, 1.0, environment, log_path)
    second_actual = frame_rgb(output, second_output_time, environment, log_path)
    second_expected = frame_rgb(source, 7.0, environment, log_path)
    gap_color = frame_rgb(source, 4.0, environment, log_path)
    require(color_distance(first_actual, first_expected) < 45, "精华首段画面与源蓝色片段不匹配")
    require(color_distance(second_actual, second_expected) < 45, "精华后段未跳过空档并接入源橙色片段")
    require(color_distance(second_actual, gap_color) > 70, "未选时间间隔画面疑似仍存在于导出视频")

    first_tone = dominant_tone(output, first_output_time, environment, log_path)
    second_tone = dominant_tone(output, second_output_time, environment, log_path)
    require(first_tone == 330, f"精华首段音调错误：检测到 {first_tone} Hz")
    require(second_tone == 660, f"精华后段音调错误：检测到 {second_tone} Hz")
    record(
        log_path,
        f"验证画面/音频顺序：首段 RGB={first_actual}, {first_tone} Hz；"
        f"后段 RGB={second_actual}, {second_tone} Hz；未选绿色间隔已剔除。",
    )


def assert_single_segment_media(
    source: Path,
    output: Path,
    environment: dict[str, str],
    log_path: Path,
) -> None:
    actual = frame_rgb(output, 0.2, environment, log_path)
    expected = frame_rgb(source, 4.3, environment, log_path)
    tone = dominant_tone(output, 0.2, environment, log_path)
    require(color_distance(actual, expected) < 45, "单段导出的画面不匹配所选字幕时间")
    require(tone == 440, f"单段导出的音频不匹配所选字幕时间：检测到 {tone} Hz")
    record(log_path, f"验证单段画面/音频：RGB={actual}, {tone} Hz。")


def assert_subtitles(
    path: Path,
    expected: list[tuple[float, float, str]],
    log_path: Path,
) -> None:
    def seconds(timestamp: str) -> float:
        hours, minutes, remainder = timestamp.split(":")
        whole_seconds, milliseconds = remainder.split(",")
        return int(hours) * 3600 + int(minutes) * 60 + int(whole_seconds) + int(milliseconds) / 1000

    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    blocks = re.split(r"\n[ \t]*\n", text)
    require(len(blocks) == len(expected), f"{path.name} 条数错误：{len(blocks)} != {len(expected)}")
    timestamp = r"\d{2}:[0-5]\d:[0-5]\d,\d{3}"
    actual_cues = []
    for index, (block, wanted) in enumerate(zip(blocks, expected), 1):
        lines = block.splitlines()
        require(len(lines) >= 3 and lines[0] == str(index), f"{path.name} 第 {index} 条编号/格式错误")
        timing = re.fullmatch(f"({timestamp}) --> ({timestamp})", lines[1])
        if timing is None:
            raise RuntimeError(f"{path.name} 第 {index} 条时间码格式错误：{lines[1]!r}")
        actual = (seconds(timing[1]), seconds(timing[2]), "\n".join(lines[2:]))
        require(
            abs(actual[0] - wanted[0]) <= 0.001
            and abs(actual[1] - wanted[1]) <= 0.001
            and actual[2] == wanted[2],
            f"{path.name} 字幕重计时错误：{actual!r}，预期 {wanted!r}",
        )
        actual_cues.append(actual)
    record(log_path, f"独立解析并验证 {path.name}：{actual_cues}")


def start_server(
    workspace: Path,
    environment: dict[str, str],
    server_log: Path,
) -> tuple[subprocess.Popen[bytes], str, object]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server_log_handle = server_log.open("wb")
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
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=server_log_handle,
        stderr=subprocess.STDOUT,
    )
    return server, f"http://127.0.0.1:{port}", server_log_handle


def wait_for_server(server: subprocess.Popen[bytes], base_url: str) -> None:
    deadline = time.monotonic() + 20
    while True:
        if server.poll() is not None:
            raise RuntimeError("CaptionCut 正式网页服务提前退出")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, "CaptionCut 网页首页响应异常")
            return
        except (OSError, urllib.error.URLError):
            if time.monotonic() >= deadline:
                raise RuntimeError("等待 CaptionCut 网页服务启动超时")
            time.sleep(0.05)


def stop_server(server: subprocess.Popen[bytes], log_handle: object) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    log_handle.close()


def download_result(page, link_name: str, target: Path) -> None:
    with page.expect_download(timeout=60000) as download_info:
        page.get_by_role("link", name=link_name).click()
    download_info.value.save_as(target)
    require(target.is_file() and target.stat().st_size > 0, f"网页下载失败：{target.name}")


def export_from_browser(
    page,
    output: Path,
    subtitles: Path,
    selected_indices: list[int],
    expected_segments: list[tuple[float, float]],
    log_path: Path,
) -> None:
    with page.expect_response(
        lambda response: response.url.endswith("/api/transcript-montage/export")
        and response.request.method == "POST",
        timeout=60000,
    ) as response_info:
        page.locator("#montageExport").click()
    response = response_info.value
    require(response.status == 200, f"网页精华导出失败：HTTP {response.status}")
    payload = response.request.post_data_json
    record(log_path, f"网页导出请求：{json.dumps(payload, ensure_ascii=False, sort_keys=True)}")
    require(payload["selected_indices"] == selected_indices, "网页未提交实际勾选的字幕序号")
    require(payload["pre_roll"] == payload["post_roll"] == PADDING, "网页未提交前后保留时间")
    result = response.json()
    record(log_path, f"网页导出响应：{json.dumps(result, ensure_ascii=False, sort_keys=True)}")
    require(len(result["segments"]) == len(expected_segments), "网页导出未正确合并重叠片段")
    output_start = 0.0
    for segment, (start, end) in zip(result["segments"], expected_segments):
        require(
            abs(segment["start"] - start) < 0.000001
            and abs(segment["end"] - end) < 0.000001
            and abs(segment["output_start"] - output_start) < 0.000001,
            f"网页导出区间/拼接时间错误：{segment}",
        )
        output_start += end - start
    require(abs(result["duration"] - output_start) < 0.000001, "网页导出总时长错误")
    require(result["subtitle_count"] == len(selected_indices), "网页导出字幕条数错误")
    page.wait_for_function(
        "() => document.querySelector('#montageResults a') !== null",
        timeout=60000,
    )
    results = page.locator("#montageResults")
    expect_count = 2
    require(results.locator("a").count() == expect_count, "网页未提供视频与 SRT 两个下载链接")
    require(
        f"导出完成：{len(expected_segments)} 段" in page.locator("#montageSummary").inner_text(),
        "网页导出摘要的片段数错误",
    )
    download_result(page, "下载精华视频", output)
    download_result(page, "下载对应 SRT", subtitles)


def exercise_browser(
    source: Path,
    source_srt: Path,
    output_dir: Path,
    environment: dict[str, str],
    log_path: Path,
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright；请安装项目 dev 依赖并安装 Chromium") from error

    server_log = output_dir / "web-server.log"
    with tempfile.TemporaryDirectory(prefix="captioncut-highlight-reel-") as workspace:
        server, base_url, server_log_handle = start_server(
            Path(workspace), environment, server_log
        )
        try:
            wait_for_server(server, base_url)
            record(log_path, f"正式 CaptionCut 网页已启动：{base_url}")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                try:
                    page = browser.new_page(
                        accept_downloads=True,
                        viewport={"width": 1440, "height": 1100},
                    )
                    page.set_default_timeout(15000)
                    page.goto(base_url, wait_until="domcontentloaded")
                    page.locator("#videoFile").set_input_files(str(source))
                    page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                    page.wait_for_function(
                        "() => document.querySelector('#status').textContent.includes('已导入')"
                    )
                    page.locator("#subtitleFile").set_input_files(str(source_srt))
                    expect(page.locator("#segments .segment")).to_have_count(len(SOURCE_CUES))

                    selections = page.locator(".montage-select input")
                    for index in (3, 1, 0):
                        selections.nth(index).check()
                    page.locator("#montagePreRoll").fill(str(PADDING))
                    page.locator("#montagePostRoll").fill(str(PADDING))
                    selected = page.locator("#montageSelected li")
                    expect(selected).to_have_count(3)
                    require(selected.nth(0).inner_text().startswith("#1 ·"), "网页选择没有按源时间排序")
                    require(selected.nth(1).inner_text().startswith("#2 ·"), "网页第二条选择顺序错误")
                    require(selected.nth(2).inner_text().startswith("#4 ·"), "网页第三条选择顺序错误")
                    expect(page.locator("#montageSummary")).to_have_text(
                        "已选 3 条字幕，按原视频顺序排列；合并后共 2 段，预计总时长 3.90 秒。"
                    )
                    page.screenshot(path=str(output_dir / "web-multi-selected.png"), full_page=True)

                    selected.nth(0).get_by_role("button", name="试听第 1 条精华片段").click()
                    page.wait_for_function(
                        "() => { const video = document.querySelector('#video'); "
                        "return !video.paused && !video.seeking && video.currentTime >= 0.5 "
                        "&& document.querySelector('#captionPreview').textContent.includes('第一段'); }"
                    )
                    preview_time = page.locator("#video").evaluate("video => video.currentTime")
                    page.wait_for_function(
                        "start => document.querySelector('#video').currentTime > start + 0.15",
                        arg=preview_time,
                    )
                    page.screenshot(path=str(output_dir / "web-preview-playing.png"), full_page=True)
                    page.wait_for_function(
                        "() => { const video = document.querySelector('#video'); "
                        "return video.paused && !video.seeking && Math.abs(video.currentTime - 1.8) < 0.06; }"
                    )
                    record(log_path, "网页试听实测：播放器持续推进、显示第一段中文字幕，并在 1.800 秒自动暂停。")

                    multi_video = output_dir / "web-multi.mp4"
                    multi_srt = output_dir / "web-multi.srt"
                    export_from_browser(page, multi_video, multi_srt, [3, 1, 0], EXPECTED_SEGMENTS, log_path)
                    page.screenshot(path=str(output_dir / "web-multi-exported.png"), full_page=True)

                    for index in (0, 1, 3):
                        selections.nth(index).uncheck()
                    selections.nth(2).check()
                    expect(page.locator("#montageSelected li")).to_have_count(1)
                    expect(page.locator("#montageSummary")).to_have_text(
                        "已选 1 条字幕，按原视频顺序排列；合并后共 1 段，预计总时长 1.20 秒。"
                    )
                    page.screenshot(path=str(output_dir / "web-single-selected.png"), full_page=True)
                    export_from_browser(
                        page,
                        output_dir / "web-single.mp4",
                        output_dir / "web-single.srt",
                        [2],
                        [(3.7, 4.9)],
                        log_path,
                    )
                    page.screenshot(path=str(output_dir / "web-single-exported.png"), full_page=True)
                    page.locator("#clipStart").fill("4.0")
                    page.locator("#clipEnd").fill("4.6")
                    for selector, filename in (
                        ("#exportVideo", "web-legacy-single.mp4"),
                        ("#exportSrt", "web-legacy-single.srt"),
                    ):
                        with page.expect_download(timeout=60000) as download_info:
                            page.locator(selector).click()
                        download_info.value.save_as(output_dir / filename)
                    page.screenshot(path=str(output_dir / "web-legacy-single-exported.png"), full_page=True)
                    record(log_path, "原有网页裁剪入口实测：4.0–4.6 秒单段视频及同步 SRT 均已下载。")
                finally:
                    browser.close()
        finally:
            stop_server(server, server_log_handle)
    if server_log.stat().st_size == 0:
        server_log.unlink()


def run_smoke(output_dir: Path, log_path: Path) -> None:
    for binary in ("ffmpeg", "ffprobe"):
        require(shutil.which(binary) is not None, f"找不到 {binary}")
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    source_path = str(PROJECT_ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (source_path, environment.get("PYTHONPATH")))
    )

    source = output_dir / "source-distinct-scenes.mp4"
    source_srt = output_dir / "source-chinese.srt"
    make_source_video(source, environment, log_path)
    write_source_subtitles(source_srt)
    source_video_hash = sha256(source)
    source_srt_hash = sha256(source_srt)
    assert_duration(source, 12.0, environment, log_path)

    common_cli = [sys.executable, "-m", "captioncut", "highlight-reel", str(source), "-s", str(source_srt)]
    run(
        [
            *common_cli,
            "--select",
            "4,2,1",
            "--padding",
            str(PADDING),
            "-o",
            str(output_dir / "cli-multi.mp4"),
            "--subtitle-output",
            str(output_dir / "cli-multi.srt"),
        ],
        environment=environment,
        log_path=log_path,
    )
    run(
        [
            *common_cli,
            "--select",
            "3",
            "--padding",
            str(PADDING),
            "-o",
            str(output_dir / "cli-single.mp4"),
            "--subtitle-output",
            str(output_dir / "cli-single.srt"),
        ],
        environment=environment,
        log_path=log_path,
    )

    run(
        [
            sys.executable, "-m", "captioncut", "subtitle-range-clip", str(source),
            "-s", str(source_srt), "--range", "3:3",
            "-o", str(output_dir / "cli-legacy-single.mp4"),
            "--subtitle-output", str(output_dir / "cli-legacy-single.srt"),
        ],
        environment=environment,
        log_path=log_path,
    )
    exercise_browser(source, source_srt, output_dir, environment, log_path)
    for prefix in ("cli", "web"):
        video = output_dir / f"{prefix}-multi.mp4"
        assert_duration(video, EXPECTED_DURATION, environment, log_path)
        assert_distinct_media(source, video, environment, log_path)
        assert_subtitles(output_dir / f"{prefix}-multi.srt", EXPECTED_RETIMED, log_path)
        for suffix, duration, timing in (
            ("single", 1.2, (0.3, 0.9)),
            ("legacy-single", 0.6, (0.0, 0.6)),
        ):
            video = output_dir / f"{prefix}-{suffix}.mp4"
            assert_duration(video, duration, environment, log_path)
            assert_subtitles(
                output_dir / f"{prefix}-{suffix}.srt",
                [(*timing, SOURCE_CUES[2][2])],
                log_path,
            )
            assert_single_segment_media(source, video, environment, log_path)

    require(sha256(source) == source_video_hash, "CLI 或网页导出修改了源视频")
    require(sha256(source_srt) == source_srt_hash, "CLI 或网页导出修改了源 SRT")
    record(log_path, f"源文件 SHA-256 未变：video={source_video_hash} srt={source_srt_hash}")
    record(
        log_path,
        "全部断言通过：真实 CLI/网页、多段选择、试听、下载、重叠合并、空档剔除、字幕重计时、单段兼容、源文件保护。",
    )


def main() -> int:
    configured = os.environ.get("CAPTIONCUT_SMOKE_OUTPUT_DIR")
    output_dir = (
        Path(configured).expanduser().resolve()
        if configured
        else PROJECT_ROOT / "verification" / "highlight_reel" / "round2"
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / "execution.log"
    log_path.write_text("字幕精华合集 Round 2 真实端到端冒烟\n", encoding="utf-8")
    record(log_path, "证据目录：$OUTPUT_DIR")
    try:
        run_smoke(output_dir, log_path)
    except Exception as error:
        record(log_path, f"失败：{type(error).__name__}: {error}")
        print(f"字幕精华合集冒烟失败：{error}", file=sys.stderr)
        return 1
    print(f"字幕精华合集 CLI/真实网页冒烟通过；视频、SRT、截图及日志已保存：{output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
