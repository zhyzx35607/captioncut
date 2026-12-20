#!/usr/bin/env python3
"""验证 CLI 与网页的双锚点字幕校正、预览、错误提示及 SRT 导出。"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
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


VIDEO_DURATION = 90.0
FRAME_WIDTH = 160
FRAME_HEIGHT = 90
SOURCE_ANCHORS = (10.0, 70.0)
TARGET_ANCHORS = (12.0, 78.0)
EXPECTED_CUES = [
    (12.0, 13.1, "开头对白\n先说第一句。"),
    (45.0, 46.1, "中间对白\n保留中文换行。"),
    (78.0, 79.1, "结尾对白\n再说最后一句。"),
]
COMMANDS: list[dict[str, Any]] = []
EVIDENCE: Path | None = None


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
        else Path(tempfile.mkdtemp(prefix="captioncut-subtitle-two-anchor-sync-evidence-"))
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def make_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_commands() -> None:
    if EVIDENCE is not None:
        write_json(EVIDENCE / "command-log.json", COMMANDS)


def run(
    command: list[str],
    *,
    cwd: Path = PROJECT_ROOT,
    timeout: int = 120,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=make_environment(),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        COMMANDS.append(
            {
                "command": command,
                "cwd": str(cwd),
                "returncode": None,
                "timed_out_after_seconds": timeout,
                "stdout": str(error.stdout or ""),
                "stderr": str(error.stderr or ""),
            }
        )
        save_commands()
        raise
    COMMANDS.append(
        {
            "command": command,
            "cwd": str(cwd),
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    )
    save_commands()
    if check and result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def create_test_video(output: Path) -> dict[str, Any]:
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
            f"color=c=0x263746:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=2:d={VIDEO_DURATION:g}",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-t",
            f"{VIDEO_DURATION:g}",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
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
            str(output),
        ]
    )
    metadata = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,width,height:format=duration",
                "-of",
                "json",
                str(output),
            ]
        ).stdout
    )
    streams = metadata.get("streams", [])
    video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    require(len(video_streams) == 1 and len(audio_streams) == 1, f"测试视频流数量异常：{metadata}")
    require(
        video_streams[0].get("width") == FRAME_WIDTH
        and video_streams[0].get("height") == FRAME_HEIGHT,
        f"测试视频尺寸或类型异常：{metadata}",
    )
    require(
        abs(float(metadata["format"]["duration"]) - VIDEO_DURATION) < 0.1,
        f"测试视频未覆盖全部字幕时间：{metadata}",
    )
    return metadata


def write_source_srt(output: Path) -> None:
    output.write_text(
        "1\n00:00:10,000 --> 00:00:11,000\n开头对白\n先说第一句。\n\n"
        "2\n00:00:40,000 --> 00:00:41,000\n中间对白\n保留中文换行。\n\n"
        "3\n00:01:10,000 --> 00:01:11,000\n结尾对白\n再说最后一句。\n",
        encoding="utf-8",
    )


def assert_expected_srt(path: Path) -> None:
    cues = read_srt(path)
    actual = [(cue.start, cue.end, cue.text) for cue in cues]
    require(len(actual) == len(EXPECTED_CUES), f"{path} 字幕条数不符：{actual}")
    for actual_cue, expected_cue in zip(actual, EXPECTED_CUES, strict=True):
        require(
            round(actual_cue[0] * 1000) == round(expected_cue[0] * 1000)
            and round(actual_cue[1] * 1000) == round(expected_cue[1] * 1000)
            and actual_cue[2] == expected_cue[2],
            f"{path} 字幕时间或文本不符，预期={EXPECTED_CUES}，实际={actual}",
        )


def retime_command(
    source_srt: Path,
    output_srt: Path | None,
    source_anchors: tuple[float, float] = SOURCE_ANCHORS,
    target_anchors: tuple[float, float] = TARGET_ANCHORS,
    *,
    preview_only: bool = False,
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "captioncut",
        "retime",
        str(source_srt),
        "--source-a",
        str(source_anchors[0]),
        "--target-a",
        str(target_anchors[0]),
        "--source-b",
        str(source_anchors[1]),
        "--target-b",
        str(target_anchors[1]),
    ]
    if preview_only:
        require(output_srt is None, "CLI 预览命令不能指定输出文件")
        command.append("--preview-only")
    else:
        require(output_srt is not None, "CLI 导出命令必须指定输出文件")
        command.extend(("--output", str(output_srt)))
    return command


def check_cli(source_srt: Path, output_srt: Path, work_dir: Path) -> dict[str, Any]:
    files_before_preview = {path.name for path in work_dir.iterdir()}
    preview = run(retime_command(source_srt, None, preview_only=True))
    require("锚点 A（原字幕 → 视频）：10.000 秒 → 12.000 秒" in preview.stdout, "CLI 预览未显示锚点 A")
    require("锚点 B（原字幕 → 视频）：70.000 秒 → 78.000 秒" in preview.stdout, "CLI 预览未显示锚点 B")
    require("仅预览，未写入输出文件。" in preview.stdout, "CLI 未确认预览模式未写入文件")
    require(
        {path.name for path in work_dir.iterdir()} == files_before_preview,
        "CLI 预览模式生成了文件",
    )

    result = run(retime_command(source_srt, output_srt))
    require(
        f"调整后的字幕已导出：{output_srt}" in result.stdout,
        f"CLI 未确认导出调整后的字幕：{result.stdout}",
    )
    assert_expected_srt(output_srt)
    rejected: dict[str, str] = {}
    invalid_cases = (
        ("duplicate_source", (10.0, 10.0), TARGET_ANCHORS, "原字幕的两个对齐点不能相同"),
        ("reversed_source", (70.0, 10.0), TARGET_ANCHORS, "第二个原字幕对齐点必须晚于第一个对齐点"),
        ("duplicate_target", SOURCE_ANCHORS, (12.0, 12.0), "视频的两个目标时间不能相同"),
        (
            "reversed_target",
            SOURCE_ANCHORS,
            (78.0, 12.0),
            "视频目标时间顺序与原字幕相反，不能进行反向映射",
        ),
    )
    for name, source_anchors, target_anchors, expected_error in invalid_cases:
        invalid_output = work_dir / f"{name}.srt"
        invalid_result = run(
            retime_command(source_srt, invalid_output, source_anchors, target_anchors),
            check=False,
        )
        require(invalid_result.returncode != 0, f"CLI 未拒绝 {name}")
        require(expected_error in invalid_result.stderr, f"CLI 缺少中文提示：{invalid_result.stderr}")
        require(not invalid_output.exists(), f"CLI 为无效输入生成了输出：{invalid_output}")
        rejected[name] = invalid_result.stderr.strip()

    negative_source = work_dir / "negative-mapped-start.srt"
    negative_source_bytes = (
        "1\n00:00:00,000 --> 00:00:00,500\n负起点字幕不能裁切。\n"
    ).encode("utf-8")
    negative_source.write_bytes(negative_source_bytes)
    negative_output = work_dir / "negative-mapped-start-output.srt"
    negative_result = run(
        retime_command(
            negative_source,
            negative_output,
            source_anchors=(2.0, 12.0),
            target_anchors=(0.0, 10.0),
        ),
        check=False,
    )
    require(negative_result.returncode != 0, "CLI 未拒绝校正后出现负起点的字幕")
    require(
        "第 1 条字幕校正后开始时间不能小于 0" in negative_result.stderr,
        f"CLI 缺少负起点中文提示：{negative_result.stderr}",
    )
    require(not negative_result.stdout.strip(), "负起点 CLI 校正意外产生标准输出")
    require("Traceback" not in negative_result.stderr, "负起点 CLI 校正显示了 Python 回溯")
    require(negative_source.read_bytes() == negative_source_bytes, "负起点 CLI 校正修改了源字幕")
    require(not negative_output.exists(), "CLI 为负起点字幕生成了输出")
    rejected["negative_mapped_start"] = negative_result.stderr.strip()
    return {
        "preview_stdout": preview.stdout.strip(),
        "srt": str(output_srt),
        "sha256": sha256(output_srt),
        "rejected_inputs": rejected,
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


def check_web(video: Path, source_srt: Path, work_dir: Path, evidence: Path) -> dict[str, Any]:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("网页验收需要已安装的 Python Playwright 包") from error

    workspace = work_dir / "web-workspace"
    workspace.mkdir()
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    command = [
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
    ]
    server_log = (evidence / "web-server.log").open("wb")
    server = subprocess.Popen(
        command,
        cwd=PROJECT_ROOT,
        env=make_environment(),
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    server_evidence = {
        "command": command,
        "cwd": str(PROJECT_ROOT),
        "pid": server.pid,
        "mode": "background_server",
        "returncode": None,
        "stdout_and_stderr": str(evidence / "web-server.log"),
    }
    COMMANDS.append(server_evidence)
    save_commands()
    browser_log: dict[str, list[Any]] = {
        "console_errors": [],
        "page_errors": [],
        "http_5xx": [],
        "export_responses": [],
    }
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
                page.on(
                    "console",
                    lambda message: browser_log["console_errors"].append(
                        {"text": message.text, "location": message.location}
                    )
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: browser_log["page_errors"].append(str(error)))

                def collect_response(response: Any) -> None:
                    if response.status >= 500:
                        browser_log["http_5xx"].append(
                            {"url": response.url, "status": response.status}
                        )
                    if response.url.endswith("/api/subtitles/export"):
                        browser_log["export_responses"].append(
                            {"url": response.url, "status": response.status}
                        )

                page.on("response", collect_response)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(video))
                page.wait_for_function(
                    "() => { const video = document.querySelector('#video'); "
                    "return video && video.readyState >= 2 && video.videoWidth > 0; }",
                    timeout=20_000,
                )
                page.locator("#subtitleFile").set_input_files(str(source_srt))
                expect(page.locator("#segments .segment")).to_have_count(3)
                video_url = page.locator("#video").get_attribute("src")
                source_cues = read_srt(source_srt)

                def assert_editor_cues(expected: list[tuple[float, float, str]]) -> None:
                    for row, expected_cue in zip(
                        page.locator("#segments .segment").all(), expected, strict=True
                    ):
                        numbers = row.locator("input[type=number]")
                        actual_cue = (
                            float(numbers.nth(0).input_value()),
                            float(numbers.nth(1).input_value()),
                            row.locator("textarea").input_value(),
                        )
                        require(
                            round(actual_cue[0] * 1000) == round(expected_cue[0] * 1000)
                            and round(actual_cue[1] * 1000) == round(expected_cue[1] * 1000)
                            and actual_cue[2] == expected_cue[2],
                            f"网页字幕时间或多行文本不符：预期={expected_cue}，实际={actual_cue}",
                        )

                original_cues = [(cue.start, cue.end, cue.text) for cue in source_cues]
                assert_editor_cues(original_cues)

                for selector, dialogue in (
                    ("#retimeCueA", "开头对白"),
                    ("#retimeCueB", "结尾对白"),
                ):
                    option = page.locator(f"{selector} option").filter(has_text=dialogue).first
                    page.locator(selector).select_option(option.get_attribute("value"))
                page.locator("#retimeTargetA").fill(str(TARGET_ANCHORS[0]))
                page.locator("#retimeTargetB").fill(str(TARGET_ANCHORS[1]))

                comparison = page.locator("#retimeComparison")
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& document.querySelectorAll('#retimeComparison tbody tr').length === 3"
                )
                comparison_text = comparison.inner_text()
                for expected in ("12.00–13.10", "45.00–46.10", "78.00–79.10"):
                    require(expected in comparison_text, f"网页双锚点预览缺少 {expected}：{comparison_text}")
                expected_comparison = [
                    ("10.00–11.00 秒", "12.00–13.10 秒"),
                    ("40.00–41.00 秒", "45.00–46.10 秒"),
                    ("70.00–71.00 秒", "78.00–79.10 秒"),
                ]
                for row, expected_cue, expected_times in zip(
                    comparison.locator("tbody tr").all(),
                    EXPECTED_CUES,
                    expected_comparison,
                    strict=True,
                ):
                    cells = row.locator("td")
                    require(
                        cells.nth(1).inner_text()
                        == expected_times[0]
                        and cells.nth(2).inner_text() == expected_times[1]
                        and cells.nth(3).text_content() == expected_cue[2],
                        "网页校正对照表未完整保留源时间、目标时间和中文多行文本",
                    )
                require(page.locator("#retimeApply").is_enabled(), "有效预览未启用应用按钮")
                require(page.locator("#exportSrt").is_disabled(), "未确认校正预览前仍可导出")
                assert_editor_cues(original_cues)
                page.locator("#video").evaluate(
                    "(video, position) => { video.pause(); video.currentTime = position; }", 45.05
                )
                page.wait_for_function(
                    "(text) => document.querySelector('#captionPreview').textContent === text",
                    arg=EXPECTED_CUES[1][2],
                )
                comparison.screenshot(path=str(evidence / "web-comparison.png"))
                page.locator(".preview").screenshot(path=str(evidence / "web-player-preview.png"))
                page.screenshot(path=str(evidence / "web-page.png"), full_page=True)

                rejected: dict[str, str] = {}
                for name, cue_a, cue_b, target_a, target_b, expected_error in (
                    (
                        "duplicate_source",
                        "0",
                        "0",
                        "12",
                        "78",
                        "原字幕的两个对齐点不能使用同一句对白",
                    ),
                    (
                        "reversed_source",
                        "2",
                        "0",
                        "12",
                        "78",
                        "第二个原字幕对齐点必须晚于第一个对齐点",
                    ),
                    (
                        "duplicate_target",
                        "0",
                        "2",
                        "12",
                        "12",
                        "视频的两个目标时间不能相同",
                    ),
                    (
                        "reversed_target",
                        "0",
                        "2",
                        "78",
                        "12",
                        "不能进行反向映射",
                    ),
                ):
                    page.locator("#retimeCueA").select_option(cue_a)
                    page.locator("#retimeCueB").select_option(cue_b)
                    page.locator("#retimeTargetA").fill(target_a)
                    page.locator("#retimeTargetB").fill(target_b)
                    expect(page.locator("#retimeStatus")).to_contain_text(expected_error)
                    require(page.locator("#retimeApply").is_disabled(), f"网页未拒绝 {name}")
                    require(comparison.is_hidden(), f"无效输入 {name} 留下了可应用的预览")
                    rejected[name] = page.locator("#retimeStatus").inner_text()
                    assert_editor_cues(original_cues)
                page.locator(".retime-workspace").screenshot(
                    path=str(evidence / "web-invalid-input.png")
                )

                page.locator("#retimeTargetA").fill(str(TARGET_ANCHORS[0]))
                page.locator("#retimeTargetB").fill(str(TARGET_ANCHORS[1]))
                page.wait_for_function(
                    "() => !document.querySelector('#retimeComparison').hidden "
                    "&& document.querySelectorAll('#retimeComparison tbody tr').length === 3"
                )
                require(page.locator("#retimeApply").is_enabled(), "恢复有效目标后未启用应用按钮")
                page.locator("#retimeApply").click()
                page.wait_for_function("() => !document.querySelector('#exportSrt').disabled")
                assert_editor_cues(EXPECTED_CUES)
                require(
                    page.locator("#video").get_attribute("src") == video_url,
                    "字幕双锚点校正替换了播放器视频",
                )

                downloaded_srt = evidence / "web-retimed.srt"
                with page.expect_download(timeout=20_000) as download_info:
                    page.locator("#exportSrt").click()
                download_info.value.save_as(downloaded_srt)
                assert_expected_srt(downloaded_srt)
                page.locator("#retimeUndo").click()
                expect(page.locator("#retimeStatus")).to_contain_text("恢复原字幕时间")
                assert_editor_cues(original_cues)
                require(page.locator("#retimeUndo").is_hidden(), "撤销后仍显示撤销按钮")
                require(not browser_log["console_errors"], f"浏览器 console.error：{browser_log}")
                require(not browser_log["page_errors"], f"浏览器 pageerror：{browser_log}")
                require(not browser_log["http_5xx"], f"网页发生 HTTP 5xx：{browser_log}")
                require(
                    len(browser_log["export_responses"]) == 1
                    and browser_log["export_responses"][0]["status"] == 200,
                    f"网页真实导出请求异常：{browser_log}",
                )
                return {
                    "srt": str(downloaded_srt),
                    "sha256": sha256(downloaded_srt),
                    "comparison_screenshot": str(evidence / "web-comparison.png"),
                    "player_screenshot": str(evidence / "web-player-preview.png"),
                    "page_screenshot": str(evidence / "web-page.png"),
                    "invalid_input_screenshot": str(evidence / "web-invalid-input.png"),
                    "rejected_inputs": rejected,
                    "download_name": download_info.value.suggested_filename,
                    "browser_log": str(evidence / "browser-log.json"),
                    "undo_restored_original_cues": True,
                }
            except Exception:
                if "page" in locals() and not page.is_closed():
                    try:
                        page.screenshot(path=str(evidence / "web-failure.png"), full_page=True)
                    except Exception:
                        pass
                raise
            finally:
                browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
        server_log.close()
        server_evidence["returncode"] = server.returncode
        save_commands()
        write_json(evidence / "browser-log.json", browser_log)


def main() -> int:
    global EVIDENCE
    evidence = evidence_directory()
    EVIDENCE = evidence
    save_commands()
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中")

    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as error:
        raise RuntimeError("网页验收需要已安装的 Python Playwright 包") from error

    with tempfile.TemporaryDirectory(prefix="captioncut-two-anchor-sync-") as temporary:
        work_dir = Path(temporary)
        video = work_dir / "source.mp4"
        source_srt = work_dir / "source.srt"
        video_metadata = create_test_video(video)
        write_source_srt(source_srt)
        evidence_video = evidence / "source.mp4"
        evidence_srt = evidence / "source.srt"
        shutil.copy2(video, evidence_video)
        shutil.copy2(source_srt, evidence_srt)
        original_video_bytes = video.read_bytes()
        original_srt_bytes = source_srt.read_bytes()
        original_hashes = {"video": sha256(video), "srt": sha256(source_srt)}

        cli_output = evidence / "cli-retimed.srt"
        cli_result = check_cli(source_srt, cli_output, work_dir)
        web_result = check_web(video, source_srt, work_dir, evidence)
        require(video.read_bytes() == original_video_bytes, "验证流程修改了输入视频字节")
        require(source_srt.read_bytes() == original_srt_bytes, "验证流程修改了原始 SRT 字节")
        require(evidence_video.read_bytes() == original_video_bytes, "视频证据副本与源文件不同")
        require(evidence_srt.read_bytes() == original_srt_bytes, "字幕证据副本与源文件不同")
        require(
            read_srt(cli_output) == read_srt(Path(web_result["srt"])),
            "CLI 与网页下载的双锚点校正 SRT 不一致",
        )

        report = {
            "status": "passed",
            "execution_command": (
                f"CAPTIONCUT_VERIFY_DIR={shlex.quote(str(evidence))} "
                f"{shlex.join([sys.executable, *sys.argv])}"
            ),
            "cwd": str(PROJECT_ROOT),
            "python_version": sys.version,
            "playwright_browser_path": os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
            "ffmpeg_version": run(["ffmpeg", "-version"]).stdout.splitlines()[0],
            "ffprobe_version": run(["ffprobe", "-version"]).stdout.splitlines()[0],
            "anchors": {
                "source": list(SOURCE_ANCHORS),
                "target": list(TARGET_ANCHORS),
            },
            "expected_cues": [
                {"start": start, "end": end, "text": text}
                for start, end, text in EXPECTED_CUES
            ],
            "source": {
                "video": str(evidence_video),
                "video_sha256": original_hashes["video"],
                "srt": str(evidence_srt),
                "srt_sha256": original_hashes["srt"],
                "source_video_bytes_unchanged": True,
                "source_srt_bytes_unchanged": True,
                "video_metadata": video_metadata,
            },
            "cli": cli_result,
            "web": web_result,
        }
        write_json(evidence / "two-anchor-sync.json", report)

    save_commands()
    print("双锚点字幕同步冒烟通过：CLI 与网页预览、校正及 SRT 导出一致。")
    print(f"验证证据目录：{evidence}")
    print(f"验收摘要：{evidence / 'two-anchor-sync.json'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        if EVIDENCE is not None:
            write_json(EVIDENCE / "failure.json", {"status": "failed", "error": str(error)})
            print(f"失败证据目录：{EVIDENCE}", file=sys.stderr)
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
