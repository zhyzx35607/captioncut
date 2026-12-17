#!/usr/bin/env python3
"""实跑 CLI 与网页，验证 SRT/WebVTT 偏移、预览及导出。"""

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

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import SubtitleCue, read_srt, read_vtt  # noqa: E402


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    source_path = str(SOURCE_ROOT)
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (source_path, environment.get("PYTHONPATH")) if path
    )
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def verify_web_preview_and_downloads(
    work_dir: Path,
    source: Path,
    srt_path: Path,
    vtt_path: Path,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "网页冒烟需要 Playwright，请在项目开发环境中安装依赖后重试。"
        ) from error

    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]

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
            str(work_dir / "web-workspace"),
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"

    try:
        deadline = time.monotonic() + 15
        while True:
            if server.poll() is not None:
                raise RuntimeError("CaptionCut 网页服务在启动完成前退出。")
            try:
                with urllib.request.urlopen(base_url, timeout=1) as response:
                    require(
                        b"CaptionCut" in response.read(),
                        "CaptionCut 网页未返回预期内容。",
                    )
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("等待 CaptionCut 网页服务就绪超时。")
                time.sleep(0.05)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                errors: list[str] = []
                page.on(
                    "console",
                    lambda message: errors.append(f"console.error：{message.text}")
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: errors.append(f"pageerror：{error}"))
                page.on(
                    "response",
                    lambda response: errors.append(
                        f"HTTP {response.status} {response.url}"
                    )
                    if response.status >= 400
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source))
                page.wait_for_function(
                    "() => document.querySelector('#video').readyState >= 2"
                )
                page.wait_for_function(
                    "() => document.querySelector('#status').textContent.includes('可导入 SRT / WebVTT')"
                )

                check_web_subtitle(
                    page,
                    work_dir,
                    srt_path,
                    expected_text="SRT OFFSET CHECK",
                    offset="0.5",
                    hidden_time=1.1,
                    visible_time=1.75,
                    expected_cue=SubtitleCue(1.5, 2.0, "SRT OFFSET CHECK"),
                    download_prefix="srt-input",
                )
                check_web_subtitle(
                    page,
                    work_dir,
                    vtt_path,
                    expected_text="VTT OFFSET CHECK",
                    offset="-0.25",
                    hidden_time=1.4,
                    visible_time=0.9,
                    expected_cue=SubtitleCue(0.75, 1.25, "VTT OFFSET CHECK"),
                    download_prefix="vtt-input",
                )
                require(not errors, "\n".join(errors))
            finally:
                browser.close()
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=10)


def check_web_subtitle(
    page,
    work_dir: Path,
    subtitle_path: Path,
    *,
    expected_text: str,
    offset: str,
    hidden_time: float,
    visible_time: float,
    expected_cue: SubtitleCue,
    download_prefix: str,
) -> None:
    page.locator("#subtitleFile").set_input_files(str(subtitle_path))
    page.wait_for_function(
        "text => Array.from(document.querySelectorAll('#segments textarea'))"
        ".some(textarea => textarea.value.includes(text))",
        arg=expected_text,
    )
    page.locator("#offset").fill(offset)
    for timestamp, caption in ((hidden_time, ""), (visible_time, expected_text)):
        page.locator("#video").evaluate(
            "(video, time) => { video.pause(); video.currentTime = time; }", timestamp
        )
        page.wait_for_function(
            "time => { const video = document.querySelector('#video'); "
            "return !video.seeking && Math.abs(video.currentTime - time) < 0.01; }",
            arg=timestamp,
        )
        page.wait_for_function(
            "text => document.querySelector('#captionPreview').textContent === text",
            arg=caption,
        )

    for format_name, reader in (("srt", read_srt), ("vtt", read_vtt)):
        page.locator("#subtitleExportFormat").select_option(format_name)
        with page.expect_download() as download_info:
            page.locator("#exportSrt").click()
        download = download_info.value
        require(
            download.suggested_filename.endswith(f".{format_name}"),
            f"网页下载文件扩展名错误：{download.suggested_filename}",
        )
        output_path = work_dir / f"{download_prefix}.{format_name}"
        download.save_as(output_path)
        actual_cues = reader(output_path)
        require(
            actual_cues == [expected_cue],
            f"网页导出的 {format_name.upper()} 时间或文本错误：{actual_cues}",
        )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_video(path: Path, *, expected_duration: float) -> None:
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
        ]
    )
    metadata = json.loads(result.stdout)
    video_streams = [
        stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"{path} 应包含一个视频流：{metadata}")
    require(video_streams[0].get("width", 0) > 0, f"{path} 视频宽度无效：{metadata}")
    require(video_streams[0].get("height", 0) > 0, f"{path} 视频高度无效：{metadata}")
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.2,
        f"{path} 时长错误：{duration:.3f} 秒，预期 {expected_duration:.3f} 秒",
    )
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])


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
    require(len(result.stdout) == 320 * 180 * 3, f"预览帧大小无效：{len(result.stdout)} 字节")
    return sum(
        red > 150 and green > 150 and blue > 150
        for red, green, blue in zip(
            result.stdout[0::3], result.stdout[1::3], result.stdout[2::3], strict=True
        )
    )


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请先安装 FFmpeg 并确保它在 PATH 中。")

    captioncut = [sys.executable, "-m", "captioncut"]
    help_result = run([*captioncut, "preview", "--help"])
    require(
        "--offset" in help_result.stdout,
        "captioncut preview 尚未提供 --offset；预期用法：preview VIDEO -s SRT --offset SECONDS -o OUTPUT",
    )

    with tempfile.TemporaryDirectory(
        prefix="captioncut-subtitle-offset-",
        dir=os.environ.get("TMPDIR") or None,
    ) as temporary:
        work_dir = Path(temporary)
        source = work_dir / "source.mp4"
        subtitles = work_dir / "captions.srt"
        vtt_subtitles = work_dir / "captions.vtt"
        preview = work_dir / "preview.mp4"
        rendered = work_dir / "rendered.mp4"
        corrected_srt = work_dir / "corrected.srt"
        shifted_vtt = work_dir / "shifted.vtt"
        shifted_srt = work_dir / "shifted-from-vtt.srt"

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
                "color=c=0x263746:s=320x180:r=24:d=4",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-t",
                "4",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                "-movflags",
                "+faststart",
                str(source),
            ]
        )
        subtitles.write_text(
            "1\n00:00:01,000 --> 00:00:01,500\nSRT OFFSET CHECK\n",
            encoding="utf-8",
        )
        vtt_subtitles.write_text(
            "WEBVTT\n\n00:00:01.000 --> 00:00:01.500\nVTT OFFSET CHECK\n",
            encoding="utf-8",
        )
        source_hash = sha256(source)
        offset = "0.75"

        run(
            [
                *captioncut,
                "shift-subtitles",
                str(subtitles),
                str(shifted_vtt),
                "--offset",
                offset,
            ]
        )
        shifted_vtt_cues = read_vtt(shifted_vtt)
        require(
            shifted_vtt_cues == [SubtitleCue(1.75, 2.25, "SRT OFFSET CHECK")],
            f"SRT 转 WebVTT 的 CLI 偏移或文本错误：{shifted_vtt_cues}",
        )

        run(
            [
                *captioncut,
                "shift-subtitles",
                str(vtt_subtitles),
                str(shifted_srt),
                "--offset",
                "-0.25",
            ]
        )
        shifted_srt_cues = read_srt(shifted_srt)
        require(
            shifted_srt_cues == [SubtitleCue(0.75, 1.25, "VTT OFFSET CHECK")],
            f"WebVTT 转 SRT 的 CLI 偏移或文本错误：{shifted_srt_cues}",
        )

        preview_result = run(
            [
                *captioncut,
                "preview",
                str(source),
                "-s",
                str(subtitles),
                "--offset",
                offset,
                "--start",
                "0",
                "--duration",
                "3",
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
            f"预览命令未确认导出：{preview_result.stdout}",
        )
        probe_video(preview, expected_duration=3)
        require(
            bright_pixel_count(preview, 1.1) < 20,
            "预览字幕在偏移前仍可见，偏移预览没有正确延后字幕",
        )
        require(
            bright_pixel_count(preview, 1.9) > 20,
            "预览字幕在偏移后不可见，偏移预览没有正确显示字幕",
        )

        render_result = run(
            [
                *captioncut,
                "render",
                str(source),
                "-s",
                str(subtitles),
                "--offset",
                offset,
                "--srt-output",
                str(corrected_srt),
                "-o",
                str(rendered),
            ]
        )
        require(
            f"视频已导出：{rendered}" in render_result.stdout,
            f"成片命令未确认导出：{render_result.stdout}",
        )
        require(
            f"字幕文件已导出：{corrected_srt}" in render_result.stdout,
            f"SRT 命令未确认导出：{render_result.stdout}",
        )
        corrected = corrected_srt.read_text(encoding="utf-8")
        require(
            "00:00:01,750 --> 00:00:02,250\nSRT OFFSET CHECK" in corrected,
            f"导出的 SRT 未按 {offset} 秒偏移：{corrected}",
        )
        probe_video(rendered, expected_duration=4)
        require(sha256(source) == source_hash, "偏移预览或成片导出修改了输入视频")

        verify_web_preview_and_downloads(
            work_dir,
            source,
            subtitles,
            vtt_subtitles,
        )

    print("字幕偏移冒烟通过：CLI、网页预览、SRT/WebVTT 下载与成片均符合预期。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
