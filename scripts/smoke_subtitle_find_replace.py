#!/usr/bin/env python3
"""通过真实 CLI 和网页编辑器验证字幕查找替换、预览与 SRT/VTT 导出。"""

from __future__ import annotations

import os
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

SOURCE_TEXT = (
    "1\n"
    "00:00:00,125 --> 00:00:00,725\n"
    "张小明说：张小明你好。\n\n"
    "2\n"
    "00:00:01,234 --> 00:00:01,834\n"
    "欢迎来到这里。\n\n"
    "3\n"
    "00:00:02,001 --> 00:00:02,777\n"
    "张小明负责字幕。\n第二行保持多行。\n\n"
    "4\n"
    "00:00:02,810 --> 00:00:02,950\n"
    "李小红保持不变。\n"
)
SOURCE_CUES = [
    SubtitleCue(0.125, 0.725, "张小明说：张小明你好。"),
    SubtitleCue(1.234, 1.834, "欢迎来到这里。"),
    SubtitleCue(2.001, 2.777, "张小明负责字幕。\n第二行保持多行。"),
    SubtitleCue(2.81, 2.95, "李小红保持不变。"),
]
CLI_EXPECTED_CUES = [
    SubtitleCue(0.125, 0.725, "张晓明说：张晓明你好。"),
    SOURCE_CUES[1],
    SubtitleCue(2.001, 2.777, "张晓明负责字幕。\n第二行保持多行。"),
    SOURCE_CUES[3],
]
WEB_EXPECTED_CUES = [
    SubtitleCue(0.125, 0.725, "张晓明说：张晓明你好。"),
    SOURCE_CUES[1],
    SOURCE_CUES[2],
    SOURCE_CUES[3],
]
OLD_TEXT = "张小明"
NEW_TEXT = "张晓明"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment(temporary: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.update({"PYTHONUTF8": "1", "TMPDIR": str(temporary)})
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def run_cli(
    arguments: list[str], *, work_dir: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "captioncut", "replace", *arguments]
    result = subprocess.run(
        command,
        cwd=work_dir,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"CLI 命令失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def start_server(work_dir: Path, environment: dict[str, str]) -> tuple[subprocess.Popen[str], str]:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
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
            str(work_dir / "workspace"),
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return server, f"http://127.0.0.1:{port}"


def wait_for_server(server: subprocess.Popen[str], base_url: str) -> None:
    deadline = time.monotonic() + 20
    while True:
        if server.poll() is not None:
            raise RuntimeError("CaptionCut 网页服务在就绪前退出。")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, "CaptionCut 网页服务返回错误状态。")
                require(b"CaptionCut" in response.read(), "网页服务首页内容不正确。")
            return
        except (OSError, urllib.error.URLError):
            if time.monotonic() >= deadline:
                raise RuntimeError("等待 CaptionCut 网页服务超时。")
            time.sleep(0.05)


def stop_server(server: subprocess.Popen[str]) -> None:
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def run_cli_flow(temporary: Path, environment: dict[str, str]) -> None:
    source_path = temporary / "原始字幕.srt"
    output_path = temporary / "替换结果.srt"
    source_path.write_text(SOURCE_TEXT, encoding="utf-8")
    original_bytes = source_path.read_bytes()
    require(read_srt(source_path) == SOURCE_CUES, "CLI 冒烟输入字幕或时间码无效。")

    preview = run_cli(
        [str(source_path), "--find", OLD_TEXT, "--replace", NEW_TEXT],
        work_dir=temporary,
        environment=environment,
    )
    require("共命中 2 条字幕，匹配文本共 3 处。" in preview.stdout, "CLI 预览命中数不正确。")
    for timestamp in ("0.125–0.725 秒", "2.001–2.777 秒"):
        require(timestamp in preview.stdout, f"CLI 预览缺少原时间范围：{timestamp}。")
    require("张小明说：张小明你好。" in preview.stdout, "CLI 预览未显示替换前文本。")
    require("张晓明说：张晓明你好。" in preview.stdout, "CLI 预览未显示替换后文本。")
    require(not output_path.exists(), "CLI 仅预览时不应创建导出文件。")
    require(source_path.read_bytes() == original_bytes, "CLI 预览修改了输入字幕。")

    run_cli(
        [
            str(source_path),
            "--find",
            OLD_TEXT,
            "--replace",
            NEW_TEXT,
            "--select",
            "1,3",
            "--output",
            str(output_path),
            "--yes",
        ],
        work_dir=temporary,
        environment=environment,
    )
    require(output_path.is_file(), "CLI 未导出替换后的字幕。")
    require(read_srt(output_path) == CLI_EXPECTED_CUES, "CLI 导出文本或时间码不正确。")
    require(source_path.read_bytes() == original_bytes, "CLI 导出修改了输入字幕。")


def download_export(page, base_url: str, format_name: str, output_path: Path):
    page.locator("#subtitleExportFormat").select_option(format_name)
    expected_label = "WebVTT" if format_name == "vtt" else "SRT"
    require(expected_label in page.locator("#replaceExport").text_content(), "导出按钮格式文案不正确。")
    with page.expect_response(
        lambda response: response.url.endswith("/api/subtitles/export")
    ) as export_response:
        page.locator("#replaceExport").click()
    response = export_response.value
    require(response.status == 200, f"网页导出返回 HTTP {response.status}。")
    result = response.json()
    require(result["format"] == format_name, "网页导出格式响应不正确。")
    require(result["name"].endswith(f".{format_name}"), "网页导出扩展名不正确。")
    with urllib.request.urlopen(base_url + result["url"], timeout=10) as download:
        require(download.status == 200, f"网页下载返回 HTTP {download.status}。")
        output_path.write_bytes(download.read())
    return result


def run_web_flow(temporary: Path, environment: dict[str, str]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("网页冒烟需要 Playwright 开发依赖。") from error

    source_path = temporary / "网页原始字幕.srt"
    source_path.write_text(SOURCE_TEXT, encoding="utf-8")
    original_bytes = source_path.read_bytes()
    server, base_url = start_server(temporary, environment)
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            browser_errors: list[str] = []
            try:
                page = browser.new_page(accept_downloads=True)
                page.on(
                    "console",
                    lambda message: browser_errors.append(f"console: {message.text}")
                    if message.type == "error"
                    else None,
                )
                page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
                page.on(
                    "response",
                    lambda response: browser_errors.append(
                        f"HTTP {response.status}: {response.url}"
                    )
                    if response.status >= 500
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#videoFile").set_input_files(str(PROJECT_ROOT / "tests/fixtures/sample.mp4"))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#subtitleFile").set_input_files(str(source_path))
                page.wait_for_function(
                    "() => document.querySelectorAll('#segments .segment').length === 4"
                )
                page.locator("#replaceOldText").fill(OLD_TEXT)
                page.locator("#replaceNewText").fill(NEW_TEXT)
                page.wait_for_function("() => !document.querySelector('#replaceFind').disabled")
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/replace/preview")
                ) as preview_response:
                    page.locator("#replaceFind").click()
                response = preview_response.value
                require(response.status == 200, f"网页预览返回 HTTP {response.status}。")
                preview = response.json()
                require(preview["count"] == 2, "网页预览命中条数不正确。")
                require([match["index"] for match in preview["matches"]] == [0, 2], "网页预览序号不正确。")
                hits = page.locator("#replaceHits .replace-hit")
                page.wait_for_function("() => document.querySelectorAll('#replaceHits .replace-hit').length === 2")
                require("第 1 条字幕 · 0.13–0.72 秒" in hits.nth(0).locator(".replace-hit-time").text_content(), "网页预览时间范围不正确。")
                require("张小明说：张小明你好。" in hits.nth(0).locator(".replace-hit-diff").text_content(), "网页预览缺少替换前文本。")
                require("张晓明说：张晓明你好。" in hits.nth(0).locator(".replace-hit-diff").text_content(), "网页预览缺少替换后文本。")
                hits.nth(1).locator("input").uncheck()
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/replace/apply")
                ) as apply_response:
                    page.locator("#replaceApply").click()
                response = apply_response.value
                require(response.status == 200, f"网页应用返回 HTTP {response.status}。")
                applied = response.json()["applied"]
                require([match["index"] for match in applied] == [0], "网页选择性应用序号不正确。")
                page.wait_for_function(
                    "() => document.querySelectorAll('#replaceHits .replace-hit').length === 1"
                )
                rows = page.locator("#segments .segment")
                require(
                    [rows.nth(index).locator("textarea").input_value() for index in range(4)]
                    == [cue.text for cue in WEB_EXPECTED_CUES],
                    "网页应用后的字幕文本不正确。",
                )
                for index, cue in enumerate(WEB_EXPECTED_CUES):
                    values = rows.nth(index).locator('input[type="number"]').all()
                    require(
                        [float(values[field].input_value()) for field in range(2)]
                        == [cue.start, cue.end],
                        f"网页应用改变了第 {index + 1} 条字幕时间码。",
                    )

                exported_srt = temporary / "网页导出.srt"
                download_export(page, base_url, "srt", exported_srt)
                require(read_srt(exported_srt) == WEB_EXPECTED_CUES, "网页 SRT 导出内容或时间码不正确。")
                require(source_path.read_bytes() == original_bytes, "网页流程修改了输入字幕。")

                exported_vtt = temporary / "网页导出.vtt"
                download_export(page, base_url, "vtt", exported_vtt)
                require(read_vtt(exported_vtt) == WEB_EXPECTED_CUES, "网页 WebVTT 导出内容或时间码不正确。")
                require(source_path.read_bytes() == original_bytes, "网页 WebVTT 流程修改了输入字幕。")
            finally:
                browser.close()
            require(not browser_errors, "浏览器发生错误：" + "; ".join(browser_errors))
    finally:
        stop_server(server)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-find-replace-") as temporary_name:
        temporary = Path(temporary_name)
        environment = make_environment(temporary)
        run_cli_flow(temporary, environment)
        run_web_flow(temporary, environment)
    print("字幕查找替换冒烟通过：CLI、网页预览、选择性应用及 SRT/WebVTT 导出均通过。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, TimeoutError) as error:
        print(f"字幕查找替换冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
