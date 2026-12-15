#!/usr/bin/env python3
"""验证 CLI 与网页播放器的字幕偏移预览和 SRT 导出时间一致。"""

from __future__ import annotations

import hashlib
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
sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import read_srt  # noqa: E402


VIDEO_DURATION = 5.0
FRAME_WIDTH = 320
FRAME_HEIGHT = 180
CAPTION_TEXT = "SYNC CHECK"
OFFSETS = (0.75, -0.75)
COMMANDS: list[dict[str, Any]] = []


def run(
    command: list[str], *, env: dict[str, str] | None = None, timeout: int = 120
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    source_path = str(SOURCE_ROOT)
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (source_path, environment.get("PYTHONPATH")) if path
    )
    if env:
        environment.update(env)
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
    COMMANDS.append(
        {
            "command": command,
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    )
    return result


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def evidence_directory() -> Path:
    configured = os.environ.get("CAPTIONCUT_VERIFY_DIR")
    directory = (
        Path(configured).expanduser()
        if configured
        else Path(tempfile.gettempdir()) / "captioncut-subtitle-sync-preview-evidence"
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def probe_video(path: Path, *, expected_duration: float) -> dict[str, Any]:
    stream_result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    metadata = json.loads(stream_result.stdout)
    video_streams = [
        stream
        for stream in metadata.get("streams", [])
        if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"{path} 应包含一个视频流：{metadata}")
    video_stream = video_streams[0]
    require(video_stream.get("width") == FRAME_WIDTH, f"{path} 视频宽度无效：{metadata}")
    require(video_stream.get("height") == FRAME_HEIGHT, f"{path} 视频高度无效：{metadata}")
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.2,
        f"{path} 时长错误：{duration:.3f} 秒，预期 {expected_duration:.3f} 秒",
    )

    frame_result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_frames",
            "-show_entries",
            "frame=key_frame,best_effort_timestamp_time,pict_type",
            "-of",
            "json",
            str(path),
        ]
    )
    frames = json.loads(frame_result.stdout).get("frames", [])
    keyframes = [
        {
            "timestamp": float(frame["best_effort_timestamp_time"]),
            "picture_type": frame.get("pict_type"),
        }
        for frame in frames
        if int(frame.get("key_frame", 0)) == 1
        and "best_effort_timestamp_time" in frame
    ]
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])
    return {
        "streams": video_streams,
        "duration": duration,
        "frame_count": len(frames),
        "keyframes": keyframes,
    }


def bright_pixel_count(video: Path, timestamp: float) -> int:
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        check=False,
        capture_output=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"无法读取 {timestamp:.3f} 秒的预览帧：{result.stderr.decode(errors='replace')}"
        )
    expected_bytes = FRAME_WIDTH * FRAME_HEIGHT * 3
    require(len(result.stdout) == expected_bytes, f"预览帧大小无效：{len(result.stdout)} 字节")
    return sum(
        red > 150 and green > 150 and blue > 150
        for red, green, blue in zip(
            result.stdout[0::3], result.stdout[1::3], result.stdout[2::3], strict=True
        )
    )


def assert_cue_times(path: Path, *, offset: float, source: Path) -> None:
    cues = read_srt(path)
    original = read_srt(source)
    expected = [
        (max(0.0, cue.start + offset), cue.end + offset, cue.text)
        for cue in original
        if cue.end + offset > 0
    ]
    require(len(cues) == len(expected), f"{path} 字幕条数不符，offset={offset}：{cues}")
    for actual, (start, end, text) in zip(cues, expected, strict=True):
        require(
            abs(actual.start - start) < 0.001
            and abs(actual.end - end) < 0.001
            and actual.text == text,
            f"{path} 时间与字幕内容不符，offset={offset}，预期={expected}，实际={cues}",
        )


def save_frame(video: Path, timestamp: float, output: Path) -> str:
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
            str(output),
        ]
    )
    require(output.is_file() and output.stat().st_size > 0, f"未生成抽帧证据：{output}")
    return str(output)


def create_test_video(source: Path) -> None:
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
            "-g",
            "24",
            "-keyint_min",
            "24",
            "-sc_threshold",
            "0",
            "-force_key_frames",
            "expr:gte(t,n_forced*1)",
            "-movflags",
            "+faststart",
            str(source),
        ]
    )


def check_cli(
    source: Path,
    subtitles: Path,
    work_dir: Path,
    evidence: Path,
) -> dict[str, Any]:
    captioncut = [sys.executable, "-m", "captioncut"]
    help_result = run([*captioncut, "preview", "--help"])
    require("--offset" in help_result.stdout, "captioncut preview 未提供 --offset")
    outputs: dict[str, Any] = {}

    for offset in OFFSETS:
        label = "positive" if offset > 0 else "negative"
        offset_text = f"{offset:+g}"
        preview = work_dir / f"cli-preview-{label}.mp4"
        rendered = work_dir / f"cli-render-{label}.mp4"
        corrected_srt = evidence / f"cli-{label}.srt"

        preview_result = run(
            [
                *captioncut,
                "preview",
                str(source),
                "-s",
                str(subtitles),
                "--offset",
                offset_text,
                "--start",
                "0",
                "--duration",
                "4",
                "--font-size",
                "36",
                "--position-x",
                "50",
                "--position-y",
                "50",
                "-o",
                str(preview),
            ]
        )
        require(
            f"预览视频已导出：{preview}" in preview_result.stdout,
            f"CLI {label} 偏移预览未确认导出：{preview_result.stdout}",
        )
        preview_probe = probe_video(preview, expected_duration=4.0)
        expected_start = 2.0 + offset
        expected_end = 2.5 + offset
        before_time = expected_start - 0.2
        active_time = expected_start + 0.15
        after_time = expected_end + 0.15
        before_pixels = bright_pixel_count(preview, before_time)
        active_pixels = bright_pixel_count(preview, active_time)
        after_pixels = bright_pixel_count(preview, after_time)
        require(
            before_pixels < 30,
            f"CLI {label} 偏移字幕在预期开始前仍可见",
        )
        require(
            active_pixels > 20,
            f"CLI {label} 偏移字幕在预期时间内不可见",
        )
        require(
            after_pixels < 30,
            f"CLI {label} 偏移字幕在预期结束后仍可见",
        )
        frame_checks = {
            "before": {
                "timestamp": before_time,
                "bright_pixels": before_pixels,
                "image": save_frame(preview, before_time, evidence / f"cli-{label}-before.png"),
            },
            "active": {
                "timestamp": active_time,
                "bright_pixels": active_pixels,
                "image": save_frame(preview, active_time, evidence / f"cli-{label}-active.png"),
            },
            "after": {
                "timestamp": after_time,
                "bright_pixels": after_pixels,
                "image": save_frame(preview, after_time, evidence / f"cli-{label}-after.png"),
            },
        }
        if offset < 0:
            crossing_pixels = bright_pixel_count(preview, 0.1)
            dropped_after_pixels = bright_pixel_count(preview, 0.35)
            require(crossing_pixels > 20, "CLI 提前偏移未在零点显示跨零字幕")
            require(dropped_after_pixels < 30, "CLI 跨零字幕结束后仍可见")
            frame_checks["crossing_zero"] = {
                "timestamp": 0.1,
                "bright_pixels": crossing_pixels,
                "image": save_frame(preview, 0.1, evidence / "cli-negative-crossing-zero.png"),
            }
            frame_checks["after_crossing_zero"] = {
                "timestamp": 0.35,
                "bright_pixels": dropped_after_pixels,
                "image": save_frame(preview, 0.35, evidence / "cli-negative-after-crossing-zero.png"),
            }

        render_result = run(
            [
                *captioncut,
                "render",
                str(source),
                "-s",
                str(subtitles),
                "--offset",
                offset_text,
                "--srt-output",
                str(corrected_srt),
                "-o",
                str(rendered),
            ]
        )
        require(
            f"视频已导出：{rendered}" in render_result.stdout,
            f"CLI {label} 成片未确认导出：{render_result.stdout}",
        )
        require(
            f"字幕文件已导出：{corrected_srt}" in render_result.stdout,
            f"CLI {label} SRT 未确认导出：{render_result.stdout}",
        )
        assert_cue_times(corrected_srt, offset=offset, source=subtitles)
        outputs[label] = {
            "offset": offset,
            "preview": preview_probe,
            "render": probe_video(rendered, expected_duration=VIDEO_DURATION),
            "srt": str(corrected_srt),
            "srt_sha256": sha256(corrected_srt),
            "preview_file": str(preview),
            "render_file": str(rendered),
            "frame_checks": frame_checks,
        }
    return outputs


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
    workspace.mkdir()
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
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
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_server(server, base_url)
        results: dict[str, Any] = {}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(
                    accept_downloads=True,
                    viewport={"width": 1440, "height": 1000},
                )
                page.set_default_timeout(15_000)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source))
                page.wait_for_function(
                    "() => { const video = document.querySelector('#video'); "
                    "return video && video.readyState >= 2 && video.videoWidth > 0; }",
                    timeout=20_000,
                )
                page.locator("#subtitleFile").set_input_files(str(subtitles))
                expect(page.locator("#segments .segment")).to_have_count(3)

                video_name = page.evaluate("window.captionCutCropState.videoName")
                require(bool(video_name), "网页未完成视频导入")
                uploaded_video = workspace / "uploads" / video_name
                require(uploaded_video.is_file(), f"网页工作区未保存上传视频：{uploaded_video}")
                require(
                    sha256(uploaded_video) == sha256(source),
                    "网页上传后的工作区视频与输入文件哈希不一致",
                )

                for offset in OFFSETS:
                    label = "positive" if offset > 0 else "negative"
                    start = 2.0 + offset
                    end = 2.5 + offset
                    page.locator("#offset").fill(f"{offset:g}")
                    set_video_time(page, start + 0.15)
                    expect(page.locator("#captionPreview")).to_have_text(CAPTION_TEXT)
                    screenshot = evidence / f"web-preview-{label}.png"
                    page.locator(".preview").screenshot(path=str(screenshot))

                    set_video_time(page, start - 0.2)
                    expect(page.locator("#captionPreview")).to_be_empty()
                    set_video_time(page, end + 0.15)
                    expect(page.locator("#captionPreview")).to_be_empty()
                    set_video_time(page, start + 0.15)
                    expect(page.locator("#captionPreview")).to_have_text(CAPTION_TEXT)

                    crossing_screenshot = None
                    if offset < 0:
                        set_video_time(page, 0.1)
                        expect(page.locator("#captionPreview")).to_have_text("CROSSING ZERO")
                        crossing_screenshot = evidence / "web-negative-crossing-zero.png"
                        page.locator(".preview").screenshot(path=str(crossing_screenshot))
                        set_video_time(page, 0.35)
                        expect(page.locator("#captionPreview")).to_be_empty()
                        set_video_time(page, start + 0.15)
                        expect(page.locator("#captionPreview")).to_have_text(CAPTION_TEXT)

                    exported_srt = evidence / f"web-{label}.srt"
                    with page.expect_download(timeout=20_000) as download_info:
                        page.locator("#exportSrt").click()
                    download_info.value.save_as(exported_srt)
                    assert_cue_times(exported_srt, offset=offset, source=subtitles)
                    results[label] = {
                        "offset": offset,
                        "preview_screenshot": str(screenshot),
                        "crossing_zero_screenshot": (
                            str(crossing_screenshot) if crossing_screenshot else None
                        ),
                        "srt": str(exported_srt),
                        "srt_sha256": sha256(exported_srt),
                    }
            finally:
                browser.close()
        return results
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def save_keyframe_evidence(source: Path, evidence: Path, source_probe: dict[str, Any]) -> str:
    keyframes = source_probe["keyframes"]
    require(len(keyframes) >= 3, f"输入视频关键帧不足，ffprobe 信息：{source_probe}")
    require(
        abs(keyframes[0]["timestamp"]) < 0.05
        and any(0.8 <= item["timestamp"] <= 1.2 for item in keyframes),
        f"输入视频关键帧时间不符合预期：{keyframes}",
    )
    image_path = evidence / "source-keyframe.png"
    return save_frame(source, keyframes[0]["timestamp"], image_path)


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中")

    evidence = evidence_directory()
    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-sync-preview-") as temporary:
        work_dir = Path(temporary)
        source = work_dir / "source.mp4"
        subtitles = work_dir / "captions.srt"
        create_test_video(source)
        subtitles.write_text(
            "1\n00:00:00,200 --> 00:00:00,600\nDROPPED BEFORE ZERO\n\n"
            "2\n00:00:00,500 --> 00:00:01,000\nCROSSING ZERO\n\n"
            f"3\n00:00:02,000 --> 00:00:02,500\n{CAPTION_TEXT}\n",
            encoding="utf-8",
        )
        shutil.copy2(source, evidence / "source.mp4")
        shutil.copy2(subtitles, evidence / "source.srt")
        original_hashes = {"video": sha256(source), "srt": sha256(subtitles)}

        source_probe = probe_video(source, expected_duration=VIDEO_DURATION)
        keyframe_image = save_keyframe_evidence(source, evidence, source_probe)
        cli_results = check_cli(source, subtitles, work_dir, evidence)
        web_results = check_web(source, subtitles, work_dir, evidence)

        require(sha256(source) == original_hashes["video"], "CLI 或网页流程修改了输入视频")
        require(sha256(subtitles) == original_hashes["srt"], "CLI 或网页流程修改了输入 SRT")
        for label in ("positive", "negative"):
            require(
                read_srt(Path(cli_results[label]["srt"]))
                == read_srt(Path(web_results[label]["srt"])),
                f"CLI 与网页导出的 {label} SRT 不一致",
            )

        require(
            [cue.text for cue in read_srt(Path(cli_results["negative"]["srt"]))]
            == ["CROSSING ZERO", CAPTION_TEXT],
            "提前偏移的 SRT 未丢弃完全越过零点的字幕或未保留跨零字幕",
        )
        require(
            read_srt(Path(cli_results["negative"]["srt"]))[0].start == 0,
            "跨零字幕导出后未从零点开始",
        )
        report = {
            "execution_command": "CAPTIONCUT_VERIFY_DIR=verification/subtitle_sync_preview/ffmpeg-run-20261215 uv run python scripts/smoke_subtitle_sync_preview.py",
            "ffmpeg_version": run(["ffmpeg", "-version"]).stdout.splitlines()[0],
            "ffprobe_version": run(["ffprobe", "-version"]).stdout.splitlines()[0],
            "source": {
                **source_probe,
                "sha256": original_hashes["video"],
                "srt_sha256": original_hashes["srt"],
            },
            "keyframe_image": keyframe_image,
            "cli": cli_results,
            "web": web_results,
        }
        report_path = evidence / "subtitle-sync-preview.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (evidence / "command-log.json").write_text(
            json.dumps(COMMANDS, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print("字幕同步预览冒烟通过：CLI 与网页的正负偏移预览及 SRT 时间一致。")
    print(f"验证证据目录：{evidence}")
    print(f"关键帧图片：{keyframe_image}")
    print(f"验收摘要：{report_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
