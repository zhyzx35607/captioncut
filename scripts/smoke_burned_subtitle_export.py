#!/usr/bin/env python3
"""用真实浏览器验证网页导出的视频确实烧录了字幕。"""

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
FRAME_WIDTH = 640
FRAME_HEIGHT = 360
VIDEO_DURATION = 3.0
CUE_START = 0.75
CUE_END = 2.25
CUE_TEXT = "中文字幕烧录验收：下载成片"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_command(
    command: list[str],
    commands: list[dict[str, Any]],
    *,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    commands.append(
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


def create_test_video(path: Path, commands: list[dict[str, Any]]) -> None:
    run_command(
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
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ],
        commands,
    )


def probe_video(
    path: Path,
    commands: list[dict[str, Any]],
    *,
    expected_duration: float,
) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"视频文件不存在或为空：{path}")
    result = run_command(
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
        commands,
    )
    metadata = json.loads(result.stdout)
    video_streams = [
        stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"
    ]
    if len(video_streams) != 1:
        raise RuntimeError(f"{path} 应包含一个视频流：{metadata}")
    video_stream = video_streams[0]
    if video_stream.get("width") != FRAME_WIDTH or video_stream.get("height") != FRAME_HEIGHT:
        raise RuntimeError(f"{path} 画面尺寸不符：{metadata}")
    duration = float(metadata["format"]["duration"])
    if abs(duration - expected_duration) >= 0.2:
        raise RuntimeError(
            f"{path} 时长错误：{duration:.3f} 秒，预期 {expected_duration:.3f} 秒"
        )
    return {"metadata": metadata, "duration": duration}


def decode_video(path: Path, commands: list[dict[str, Any]]) -> None:
    run_command(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        commands,
    )


def install_ffmpeg_capture(evidence_dir: Path) -> tuple[Path, Path]:
    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path is None:
        raise RuntimeError("找不到 ffmpeg，无法捕获服务端转码命令")
    wrapper_directory = evidence_dir / "ffmpeg-capture"
    wrapper_directory.mkdir(parents=True, exist_ok=True)
    log_path = evidence_dir / "ffmpeg-transcode.jsonl"
    wrapper_path = wrapper_directory / "ffmpeg"
    wrapper_path.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "import subprocess\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"binary = {ffmpeg_path!r}\n"
        f"log_path = Path({str(log_path)!r})\n"
        "command = [binary, *sys.argv[1:]]\n"
        "result = subprocess.run(command, capture_output=True)\n"
        "record = {\n"
        "    'command': command,\n"
        "    'returncode': result.returncode,\n"
        "    'stdout': result.stdout.decode(errors='replace'),\n"
        "    'stderr': result.stderr.decode(errors='replace'),\n"
        "}\n"
        "with log_path.open('a', encoding='utf-8') as log:\n"
        "    log.write(json.dumps(record, ensure_ascii=False) + '\\n')\n"
        "sys.stdout.buffer.write(result.stdout)\n"
        "sys.stderr.buffer.write(result.stderr)\n"
        "raise SystemExit(result.returncode)\n",
        encoding="utf-8",
    )
    wrapper_path.chmod(0o755)
    log_path.touch()
    return wrapper_directory, log_path


def normalize_ocr_text(text: str) -> str:
    return "".join(character for character in text if character.isalnum())


def bright_pixel_count(path: Path, timestamp: float) -> int:
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        check=False,
        capture_output=True,
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError(
            f"无法读取 {timestamp:.3f} 秒的视频帧："
            f"{result.stderr.decode(errors='replace')}"
        )
    expected_bytes = FRAME_WIDTH * FRAME_HEIGHT * 3
    if len(result.stdout) != expected_bytes:
        raise RuntimeError(f"视频帧大小无效：{len(result.stdout)} 字节")
    return sum(
        red > 180 and green > 180 and blue > 180
        for red, green, blue in zip(
            result.stdout[0::3], result.stdout[1::3], result.stdout[2::3], strict=True
        )
    )


def available_port() -> int:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        return int(port_socket.getsockname()[1])


def start_server(
    evidence_dir: Path,
    environment: dict[str, str],
) -> tuple[subprocess.Popen[bytes], str, Any]:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    server_log_path = evidence_dir / "server.log"
    server_log = server_log_path.open("wb")
    try:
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
                str(evidence_dir / "workspace"),
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
    except BaseException:
        server_log.close()
        raise
    return server, base_url, server_log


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


def stop_server(server: subprocess.Popen[bytes]) -> None:
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def run_smoke(evidence_dir: Path) -> dict[str, Any]:
    commands: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}
    browser_events: list[dict[str, str]] = []
    summary: dict[str, Any] = {
        "status": "running",
        "evidence_directory": str(evidence_dir),
        "checks": checks,
        "commands": commands,
        "browser_events_path": str(evidence_dir / "browser-events.json"),
        "server_log_path": str(evidence_dir / "server.log"),
    }
    server: subprocess.Popen[bytes] | None = None
    server_log: Any | None = None
    page: Any | None = None
    browser: Any | None = None
    source_video = evidence_dir / "source.mp4"
    source_subtitles = evidence_dir / "captions.srt"
    downloaded_video = evidence_dir / "browser-export.mp4"
    source_frame = evidence_dir / "source-frame-1.500s.png"
    sampled_frame = evidence_dir / "downloaded-frame-1.500s.png"
    transcode_log = evidence_dir / "ffmpeg-transcode.jsonl"
    screenshot = evidence_dir / "browser.png"
    summary["screenshot_path"] = str(screenshot)
    summary["source_frame_path"] = str(source_frame)
    summary["sampled_frame_path"] = str(sampled_frame)
    summary["transcode_log_path"] = str(transcode_log)

    try:
        missing = [
            binary
            for binary in ("ffmpeg", "ffprobe", "tesseract")
            if shutil.which(binary) is None
        ]
        if missing:
            raise RuntimeError(
                f"找不到 {', '.join(missing)}，请安装 FFmpeg 和 Tesseract 并确保它们在 PATH 中。"
            )
        languages = run_command(["tesseract", "--list-langs"], commands).stdout.splitlines()
        if "chi_sim" not in languages:
            raise RuntimeError("Tesseract 缺少 chi_sim 语言数据，无法验证实际中文字幕")

        create_test_video(source_video, commands)
        source_subtitles.write_text(
            f"1\n00:00:00,750 --> 00:00:02,250\n{CUE_TEXT}\n",
            encoding="utf-8",
        )
        video_hash = sha256(source_video)
        subtitle_hash = sha256(source_subtitles)
        summary["inputs"] = {
            "video": {"path": str(source_video), "sha256_before": video_hash},
            "subtitles": {"path": str(source_subtitles), "sha256_before": subtitle_hash},
        }
        source_probe = probe_video(source_video, commands, expected_duration=VIDEO_DURATION)
        checks["generated_source_valid"] = True
        checks["source_frame_has_no_bright_subtitles"] = bright_pixel_count(source_video, 1.5) < 20
        if not checks["source_frame_has_no_bright_subtitles"]:
            raise RuntimeError("生成的源视频抽样帧包含亮色内容，无法可靠检测字幕烧录")

        environment = os.environ.copy()
        source_path = str(PROJECT_ROOT / "src")
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (source_path, environment.get("PYTHONPATH")) if path
        )
        wrapper_directory, _ = install_ffmpeg_capture(evidence_dir)
        environment["PATH"] = os.pathsep.join(
            (str(wrapper_directory), environment.get("PATH", os.defpath))
        )
        server, base_url, server_log = start_server(evidence_dir, environment)
        wait_for_server(server, base_url)
        checks["server_started"] = True

        from playwright.sync_api import expect, sync_playwright

        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch()
            except Exception as error:
                raise RuntimeError(
                    "Playwright Chromium 无法启动；请先按仓库开发检查说明安装匹配的 Chromium。"
                ) from error
            browser_context = browser.new_context(
                accept_downloads=True,
                viewport={"width": 1440, "height": 1000},
            )
            page = browser_context.new_page()
            page.set_default_timeout(20_000)
            page.on(
                "console",
                lambda message: browser_events.append(
                    {"kind": "console", "level": message.type, "text": message.text}
                )
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: browser_events.append({"kind": "pageerror", "text": str(error)}))
            page.on(
                "response",
                lambda response: browser_events.append(
                    {"kind": "http-error", "text": f"{response.status} {response.url}"}
                )
                if response.status >= 500
                else None,
            )

            try:
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(source_video))
                page.wait_for_function(
                    "() => document.querySelector('#video').readyState >= 2"
                )
                page.wait_for_function(
                    "() => document.querySelector('#status').textContent.includes('已导入 source.mp4')"
                )
                page.locator("#subtitleFile").set_input_files(str(source_subtitles))
                expect(page.locator("#segments .segment")).to_have_count(1)
                expect(page.locator("#exportVideo")).to_be_enabled()
                checks["ui_imported_source_and_subtitles"] = True

                with page.expect_download(timeout=120_000) as download_info:
                    page.locator("#exportVideo").click()
                download = download_info.value
                download.save_as(downloaded_video)
                expect(page.locator("#status")).to_contain_text("带字幕视频已导出")
                checks["ui_export_downloaded_video"] = True

                output_probe = probe_video(
                    downloaded_video,
                    commands,
                    expected_duration=VIDEO_DURATION,
                )
                checks["download_nonempty"] = downloaded_video.stat().st_size > 0
                checks["download_has_video_stream_and_expected_duration"] = True
                decode_video(downloaded_video, commands)
                checks["download_fully_decodes"] = True

                source_bright_pixels = bright_pixel_count(source_video, 1.5)
                output_bright_pixels = bright_pixel_count(downloaded_video, 1.5)
                checks["visible_subtitle_pixels_during_cue"] = (
                    source_bright_pixels < 20 and output_bright_pixels > 20
                )
                checks["subtitle_pixel_counts"] = {
                    "source": source_bright_pixels,
                    "download": output_bright_pixels,
                    "cue_text": CUE_TEXT,
                    "cue_interval_seconds": [CUE_START, CUE_END],
                    "sample_second": 1.5,
                }
                if not checks["visible_subtitle_pixels_during_cue"]:
                    raise RuntimeError(
                        "下载视频抽样帧没有检测到亮色字幕像素："
                        f"源视频={source_bright_pixels}，下载视频={output_bright_pixels}"
                    )
                run_command(
                    [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-ss",
                        "1.500",
                        "-i",
                        str(downloaded_video),
                        "-frames:v",
                        "1",
                        str(sampled_frame),
                    ],
                    commands,
                )
                run_command(
                    [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-ss",
                        "1.500",
                        "-i",
                        str(source_video),
                        "-frames:v",
                        "1",
                        str(source_frame),
                    ],
                    commands,
                )
                checks["downloaded_chinese_caption_frame_saved"] = sampled_frame.is_file()
                checks["source_comparison_frame_saved"] = source_frame.is_file()
                source_ocr = run_command(
                    ["tesseract", str(source_frame), "stdout", "-l", "chi_sim+eng", "--psm", "6"],
                    commands,
                ).stdout
                downloaded_ocr = run_command(
                    [
                        "tesseract",
                        str(sampled_frame),
                        "stdout",
                        "-l",
                        "chi_sim+eng",
                        "--psm",
                        "6",
                    ],
                    commands,
                ).stdout
                checks["subtitle_text_absent_from_source_frame"] = (
                    normalize_ocr_text(CUE_TEXT) not in normalize_ocr_text(source_ocr)
                )
                checks["subtitle_text_visible_in_download_frame"] = (
                    normalize_ocr_text(CUE_TEXT) in normalize_ocr_text(downloaded_ocr)
                )
                checks["caption_ocr"] = {
                    "language": "chi_sim+eng",
                    "source_frame_text": source_ocr.strip(),
                    "download_frame_text": downloaded_ocr.strip(),
                }
                checks["caption_assertion"] = {
                    "text": CUE_TEXT,
                    "interval_seconds": [CUE_START, CUE_END],
                    "sample_second": 1.5,
                    "source_bright_pixels_below": 20,
                    "download_bright_pixels_above": 20,
                    "source_bright_pixels": source_bright_pixels,
                    "download_bright_pixels": output_bright_pixels,
                }
                if not checks["downloaded_chinese_caption_frame_saved"] or not checks[
                    "source_comparison_frame_saved"
                ]:
                    raise RuntimeError(f"未保存烧录前后对照抽帧：{sampled_frame}")
                if not checks["subtitle_text_absent_from_source_frame"]:
                    raise RuntimeError(f"源视频抽帧意外包含验收字幕：{source_ocr.strip()}")
                if not checks["subtitle_text_visible_in_download_frame"]:
                    raise RuntimeError(
                        "下载视频抽帧未识别到实际中文字幕："
                        f"预期={CUE_TEXT}，识别={downloaded_ocr.strip()}"
                    )
                transcode_records = [
                    json.loads(line)
                    for line in transcode_log.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                checks["server_ffmpeg_transcode_succeeded"] = any(
                    record["returncode"] == 0 for record in transcode_records
                )
                if not checks["server_ffmpeg_transcode_succeeded"]:
                    raise RuntimeError(f"未捕获成功的服务端 FFmpeg 烧录命令：{transcode_log}")
                summary["transcode_count"] = len(transcode_records)

                checks["source_video_unchanged"] = sha256(source_video) == video_hash
                checks["source_subtitles_unchanged"] = sha256(source_subtitles) == subtitle_hash
                if not checks["source_video_unchanged"] or not checks["source_subtitles_unchanged"]:
                    raise RuntimeError("网页导出修改了源视频或字幕文件")
                summary["output"] = {
                    "path": str(downloaded_video),
                    "bytes": downloaded_video.stat().st_size,
                    "probe": output_probe,
                    "sha256": sha256(downloaded_video),
                }
                summary["source_probe"] = source_probe
                page.screenshot(path=str(screenshot), full_page=True)
                checks["browser_screenshot_saved"] = True
                if any(event["kind"] == "pageerror" for event in browser_events):
                    raise RuntimeError("浏览器发生页面异常，请检查 browser-events.json")
                summary["status"] = "passed"
                return summary
            finally:
                if page is not None and not screenshot.exists():
                    try:
                        page.screenshot(path=str(screenshot), full_page=True)
                    except Exception as error:
                        browser_events.append(
                            {"kind": "screenshot-error", "text": str(error)}
                        )
                browser_context.close()
                if browser is not None:
                    browser.close()
    except Exception as error:
        summary["status"] = "failed"
        summary["failure"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        if server is not None:
            stop_server(server)
            summary["server_returncode"] = server.returncode
        if server_log is not None:
            server_log.close()
        summary["inputs"] = summary.get("inputs", {})
        if source_video.is_file() and "video" in summary["inputs"]:
            summary["inputs"]["video"]["sha256_after"] = sha256(source_video)
        if source_subtitles.is_file() and "subtitles" in summary["inputs"]:
            summary["inputs"]["subtitles"]["sha256_after"] = sha256(source_subtitles)
        summary["checks"] = checks
        summary["commands"] = commands
        (evidence_dir / "browser-events.json").write_text(
            json.dumps(browser_events, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (evidence_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def main() -> int:
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
    temporary_root.mkdir(parents=True, exist_ok=True)
    evidence_dir = Path(tempfile.mkdtemp(prefix="captioncut-burned-browser-", dir=temporary_root))
    try:
        summary = run_smoke(evidence_dir)
    except Exception as error:
        print(f"浏览器字幕烧录冒烟失败：{error}", file=sys.stderr)
        print(f"诊断证据：{evidence_dir}", file=sys.stderr)
        return 1
    print(f"浏览器字幕烧录冒烟通过；诊断证据：{evidence_dir}")
    print(
        "下载视频可完整解码，1.500 秒抽帧 OCR 识别到中文字幕，输入文件保持不变。"
        f" 时长：{summary['output']['probe']['duration']:.3f} 秒。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
