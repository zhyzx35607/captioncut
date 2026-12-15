#!/usr/bin/env python3
"""验证 CLI 与网页的选中字幕范围预览、应用及 SRT 导出一致。"""

from __future__ import annotations

import json
import os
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

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
FIXTURE = PROJECT_ROOT / "scripts" / "fixtures" / "selected_range_sync.srt"
sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import read_srt  # noqa: E402


VIDEO_DURATION = 5.0
FRAME_WIDTH = 320
FRAME_HEIGHT = 180
SELECTED_START = 2
SELECTED_END = 3
RANGE_OFFSET = -0.35
ZERO_CROSSING_OFFSET = -1.25
SELECTED_NEAR_ZERO_TIME = 0.3
SELECTED_OVERLAP_TIME = 1.22
UNSELECTED_AFTER_TIME = 2.5


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run(
    command: list[str],
    *,
    environment: dict[str, str] | None = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def command_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def evidence_directory() -> Path:
    configured = os.environ.get("CAPTIONCUT_VERIFY_DIR")
    directory = (
        Path(configured).expanduser()
        if configured
        else Path(tempfile.gettempdir()) / "captioncut-selected-range-sync-evidence"
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def create_test_video(path: Path) -> None:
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
            f"color=c=0x263746:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d={VIDEO_DURATION:g}",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ]
    )


def probe_video(path: Path) -> dict[str, Any]:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height",
            "-of",
            "json",
            str(path),
        ]
    )
    return json.loads(result.stdout)


def probe_duration(path: Path) -> float:
    return float(probe_video(path)["format"]["duration"])


def extract_keyframe(video: Path, timestamp: float, output: Path) -> None:
    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-update",
            "1",
            str(output),
        ]
    )
    require(output.is_file() and output.stat().st_size > 0, f"未能抽取关键帧：{output}")


def changed_pixel_count(
    source: Path,
    rendered: Path,
    timestamp: float,
    temporary_directory: Path,
) -> int:
    raw_frames = []
    for label, video in (("source", source), ("rendered", rendered)):
        raw_frame = temporary_directory / f"{label}-{timestamp:.3f}.rgb"
        run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{timestamp:.3f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                str(raw_frame),
            ]
        )
        raw_frames.append(raw_frame.read_bytes())

    source_pixels, rendered_pixels = raw_frames
    require(
        len(source_pixels) == FRAME_WIDTH * FRAME_HEIGHT * 3
        and len(rendered_pixels) == len(source_pixels),
        f"{timestamp:.3f} 秒帧的尺寸与源视频不一致",
    )
    return sum(
        max(
            abs(source_pixels[index] - rendered_pixels[index]),
            abs(source_pixels[index + 1] - rendered_pixels[index + 1]),
            abs(source_pixels[index + 2] - rendered_pixels[index + 2]),
        )
        >= 32
        for index in range(0, len(source_pixels), 3)
    )


def assert_range_adjustment(path: Path, source: Path) -> list[dict[str, Any]]:
    original = read_srt(source)
    actual = read_srt(path)
    require(len(actual) == len(original), f"{path} 字幕条数与输入不一致")

    summaries = []
    for index, (before, after) in enumerate(zip(original, actual, strict=True), start=1):
        offset = RANGE_OFFSET if SELECTED_START <= index <= SELECTED_END else 0.0
        expected_start = before.start + offset
        expected_end = before.end + offset
        require(
            abs(after.start - expected_start) < 0.001
            and abs(after.end - expected_end) < 0.001
            and after.text == before.text,
            f"{path} 第 {index} 条字幕不符，预期 {expected_start:.3f}–{expected_end:.3f} 秒，"
            f"实际 {after.start:.3f}–{after.end:.3f} 秒：{after.text}",
        )
        summaries.append(
            {
                "cue": index,
                "start": after.start,
                "end": after.end,
                "text": after.text,
            }
        )

    require(actual[1].start < 0.2, "选中字幕没有靠近 0 秒进行校正")
    require(
        actual[2].start < actual[3].end and actual[2].end > actual[3].start,
        "第 3 条选中字幕与第 4 条未选中字幕的交叠没有保留",
    )
    return summaries


def check_cli(
    video: Path,
    subtitles: Path,
    work_dir: Path,
    evidence: Path,
) -> dict[str, Any]:
    captioncut = [sys.executable, "-m", "captioncut"]
    output = evidence / "cli-selected-range.srt"
    preview = evidence / "cli-selected-range-preview.mp4"
    result = run(
        [
            *captioncut,
            "offset-range",
            str(subtitles),
            "--start-cue",
            str(SELECTED_START),
            "--end-cue",
            str(SELECTED_END),
            "--offset",
            str(RANGE_OFFSET),
            "-o",
            str(output),
            "--video",
            str(video),
            "--preview-output",
            str(preview),
            "--preview-start",
            "0",
            "--preview-duration",
            "4",
        ],
        environment=command_environment(),
    )
    require("第 2 条" in result.stdout and "第 3 条" in result.stdout, "CLI 未显示所选范围预览")
    require(
        "偏移前 0.500–1.000 秒" in result.stdout
        and "偏移后 0.150–0.650 秒" in result.stdout
        and "偏移前 1.200–1.600 秒" in result.stdout
        and "偏移后 0.850–1.250 秒" in result.stdout,
        f"CLI 未显示所选字幕的调整前后时间：{result.stdout}",
    )
    require("字幕预览视频已导出" in result.stdout, "CLI 未确认预览视频导出")
    require(output.is_file() and preview.is_file(), "CLI 未生成范围调整 SRT 或视频预览")
    require(abs(probe_duration(preview) - 4.0) < 0.2, "CLI 范围预览视频时长不符")
    cues = assert_range_adjustment(output, subtitles)

    rejected_output = evidence / "cli-rejected-range.srt"
    rejected = subprocess.run(
        [
            *captioncut,
            "offset-range",
            str(subtitles),
            "--start-cue",
            "2",
            "--end-cue",
            "2",
            "--offset",
            str(ZERO_CROSSING_OFFSET),
            "-o",
            str(rejected_output),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env=command_environment(),
    )
    error = f"{rejected.stdout}\n{rejected.stderr}"
    require(rejected.returncode != 0, "CLI 接受了会使选中字幕完全落在零点前的范围偏移")
    require("选中范围内 1 条字幕" in error and "0 秒" in error, f"CLI 错误原因不明确：{error}")
    require(not rejected_output.exists(), "CLI 拒绝调整后仍写出了 SRT 文件")

    return {
        "srt": str(output),
        "preview": str(preview),
        "preview_duration": probe_duration(preview),
        "cues": cues,
        "zero_crossing_error": error.strip(),
    }


def available_port() -> int:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        return int(port_socket.getsockname()[1])


def wait_for_server(server: subprocess.Popen[bytes], base_url: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"CaptionCut Web 服务提前退出，退出码 {server.returncode}")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.05)
    raise RuntimeError("CaptionCut Web 服务在 15 秒内未能启动")


def set_video_time(page: Any, timestamp: float) -> None:
    page.locator("#video").evaluate(
        "(video, time) => { video.pause(); video.currentTime = time; }", timestamp
    )
    page.wait_for_function(
        "time => { const video = document.querySelector('#video'); "
        "return video && !video.seeking && Math.abs(video.currentTime - time) < 0.15; }",
        arg=timestamp,
        timeout=10_000,
    )


def check_web(
    video: Path,
    subtitles: Path,
    work_dir: Path,
    evidence: Path,
) -> dict[str, Any]:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("网页验收需要已安装的 Python Playwright 包") from error

    workspace = work_dir / "web-workspace"
    workspace.mkdir()
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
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
        cwd=work_dir,
        env=command_environment(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(
                    accept_downloads=True,
                    viewport={"width": 1440, "height": 1000},
                )
                page.set_default_timeout(15_000)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(video))
                page.wait_for_function(
                    "() => { const video = document.querySelector('#video'); "
                    "return video && video.readyState >= 2 && video.videoWidth > 0; }",
                    timeout=20_000,
                )
                page.locator("#subtitleFile").set_input_files(str(subtitles))
                expect(page.locator("#segments .segment")).to_have_count(5)

                page.locator("#rangeStart").fill("2")
                page.locator("#rangeEnd").fill("2")
                page.locator("#rangeOffset").fill(str(ZERO_CROSSING_OFFSET))
                page.locator("#previewRangeShift").click()
                error_status = page.locator("#rangeShiftStatus").inner_text()
                require(
                    "第 2 条字幕" in error_status
                    and "终点" in error_status
                    and "0 秒前" in error_status,
                    f"网页未说明选中字幕落在零点前的原因：{error_status}",
                )
                page.locator("#applyRangeShift").click()
                apply_error_status = page.locator("#rangeShiftStatus").inner_text()
                require(
                    "第 2 条字幕" in apply_error_status and "0 秒前" in apply_error_status,
                    f"网页错误范围仍被应用：{apply_error_status}",
                )
                rejected_export = evidence / "web-rejected-range.srt"
                with page.expect_download(timeout=20_000) as rejected_download:
                    page.locator("#exportSrt").click()
                rejected_download.value.save_as(rejected_export)
                require(
                    read_srt(rejected_export) == read_srt(subtitles),
                    "网页拒绝范围调整后静默丢弃或改写了字幕",
                )

                page.locator("#rangeStart").fill(str(SELECTED_START))
                page.locator("#rangeEnd").fill(str(SELECTED_END))
                page.locator("#rangeOffset").fill(str(RANGE_OFFSET))
                page.locator("#previewRangeShift").click()
                preview_status = page.locator("#rangeShiftStatus").inner_text()
                require(
                    "调整预览" in preview_status
                    and "第 2 条字幕" in preview_status
                    and "第 2 条字幕 0.500–1.000 秒 → 0.150–0.650 秒" in preview_status
                    and "第 3 条字幕 1.200–1.600 秒 → 0.850–1.250 秒" in preview_status
                    and "0.150–0.650 秒" in preview_status
                    and "0.850–1.250 秒" in preview_status,
                    f"网页范围预览时间不符：{preview_status}",
                )

                page.locator("#applyRangeShift").click()
                apply_status = page.locator("#rangeShiftStatus").inner_text()
                require(
                    "已应用" in apply_status
                    and "第 2 条字幕 0.500–1.000 秒 → 0.150–0.650 秒" in apply_status
                    and "第 3 条字幕 1.200–1.600 秒 → 0.850–1.250 秒" in apply_status,
                    f"网页应用后未显示调整前后时间：{apply_status}",
                )
                set_video_time(page, 0.05)
                expect(page.locator("#captionPreview")).to_have_text("BEFORE SELECTED RANGE")
                set_video_time(page, SELECTED_NEAR_ZERO_TIME)
                expect(page.locator("#captionPreview")).to_have_text("SELECTED NEAR ZERO")
                set_video_time(page, SELECTED_OVERLAP_TIME)
                expect(page.locator("#captionPreview")).to_contain_text("SELECTED OVERLAP CUE")
                expect(page.locator("#captionPreview")).to_contain_text("UNCHANGED OVERLAP NEIGHBOR")
                overlap_preview = evidence / "web-range-overlap-preview.png"
                page.locator(".preview").screenshot(path=str(overlap_preview))
                set_video_time(page, UNSELECTED_AFTER_TIME)
                expect(page.locator("#captionPreview")).to_have_text("AFTER SELECTED RANGE")

                exported_srt = evidence / "web-selected-range.srt"
                with page.expect_download(timeout=20_000) as download_info:
                    page.locator("#exportSrt").click()
                download_info.value.save_as(exported_srt)
                cues = assert_range_adjustment(exported_srt, subtitles)
                exported_video = evidence / "web-selected-range-export.mp4"
                with page.expect_download(timeout=120_000) as video_download:
                    page.locator("#exportVideo").click()
                video_download.value.save_as(exported_video)
                video_probe = probe_video(exported_video)
                video_stream = next(
                    stream
                    for stream in video_probe["streams"]
                    if stream["codec_type"] == "video"
                )
                require(
                    video_stream["width"] == FRAME_WIDTH
                    and video_stream["height"] == FRAME_HEIGHT,
                    f"网页导出视频尺寸不符：{video_stream}",
                )
                require(
                    abs(float(video_probe["format"]["duration"]) - VIDEO_DURATION) < 0.2,
                    f"网页导出视频时长不符：{video_probe['format']}",
                )
                keyframe_directory = evidence / "web-export-keyframes"
                keyframe_directory.mkdir(exist_ok=True)
                frame_specs = [
                    ("selected-near-zero", SELECTED_NEAR_ZERO_TIME),
                    ("selected-overlapping-unselected", SELECTED_OVERLAP_TIME),
                    ("unchanged-unselected", UNSELECTED_AFTER_TIME),
                ]
                keyframes = []
                for label, timestamp in frame_specs:
                    frame_path = keyframe_directory / f"{label}-{timestamp:.3f}s.png"
                    extract_keyframe(exported_video, timestamp, frame_path)
                    pixel_differences = changed_pixel_count(
                        video, exported_video, timestamp, work_dir
                    )
                    require(
                        pixel_differences > 100,
                        f"{timestamp:.3f} 秒导出帧未检测到字幕画面差异，差异像素 {pixel_differences}",
                    )
                    keyframes.append(
                        {
                            "label": label,
                            "timestamp": timestamp,
                            "path": str(frame_path),
                            "changed_pixels_vs_source": pixel_differences,
                        }
                    )
                return {
                    "srt": str(exported_srt),
                    "video": str(exported_video),
                    "video_probe": video_probe,
                    "keyframes": keyframes,
                    "overlap_preview_screenshot": str(overlap_preview),
                    "preview_status": preview_status,
                    "apply_status": apply_status,
                    "zero_crossing_error": error_status,
                    "rejected_srt": str(rejected_export),
                    "cues": cues,
                }
            finally:
                browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中")
    require(FIXTURE.is_file(), f"找不到选中范围验收字幕：{FIXTURE}")

    evidence = evidence_directory()
    with tempfile.TemporaryDirectory(prefix="captioncut-selected-range-sync-") as temporary:
        work_dir = Path(temporary)
        video = evidence / "selected-range-source.mp4"
        create_test_video(video)
        source_probe = evidence / "selected-range-source.srt"
        shutil.copy2(FIXTURE, source_probe)
        original_cues = read_srt(source_probe)
        require(len(original_cues) == 5, f"验收 fixture 预期 5 条字幕，实际 {len(original_cues)} 条")

        cli_results = check_cli(video, source_probe, work_dir, evidence)
        web_results = check_web(video, source_probe, work_dir, evidence)
        cli_cues = read_srt(Path(cli_results["srt"]))
        web_cues = read_srt(Path(web_results["srt"]))
        require(cli_cues == web_cues, "CLI 与网页导出的选中范围 SRT 不一致")
        require(read_srt(source_probe) == original_cues, "验收流程修改了输入字幕")

        report = {
            "fixture": str(FIXTURE),
            "selected_cues": [SELECTED_START, SELECTED_END],
            "range_offset_seconds": RANGE_OFFSET,
            "cli": cli_results,
            "web": web_results,
        }
        report_path = evidence / "selected-range-sync.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"选中字幕范围同步验收通过，证据目录：{evidence}")
        print(f"验收报告：{report_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"验收失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
