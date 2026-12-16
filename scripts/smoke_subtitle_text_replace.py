#!/usr/bin/env python3
"""用 CLI 与真实网页验证 SRT 字幕文本替换、应用和导出。"""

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
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from captioncut.subtitles import SubtitleCue, read_srt  # noqa: E402

SOURCE_TEXT = (
    "1\n"
    "00:00:00,125 --> 00:00:00,725\n"
    "张小明说：张小明你好。\n\n"
    "2\n"
    "00:00:01,234 --> 00:00:01,834\n"
    "欢迎来到这里。\n张小明负责字幕。\n\n"
    "3\n"
    "00:00:02,001 --> 00:00:02,777\n"
    "李小红保持不变。\n"
)
SOURCE_CUES = [
    SubtitleCue(0.125, 0.725, "张小明说：张小明你好。"),
    SubtitleCue(1.234, 1.834, "欢迎来到这里。\n张小明负责字幕。"),
    SubtitleCue(2.001, 2.777, "李小红保持不变。"),
]
EXPECTED_CUES = [
    SubtitleCue(0.125, 0.725, "张晓明说：张晓明你好。"),
    SubtitleCue(1.234, 1.834, "欢迎来到这里。\n张晓明负责字幕。"),
    SOURCE_CUES[2],
]
OLD_TEXT = "张小明"
NEW_TEXT = "张晓明"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def isolated_environment(home: Path) -> dict[str, str]:
    home.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    environment["HOME"] = str(home)
    environment["XDG_CONFIG_HOME"] = str(home / ".config")
    environment["PYTHONUTF8"] = "1"
    source_path = str(PROJECT_ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (source_path, environment.get("PYTHONPATH")) if path
    )
    return environment


def run(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def artifact_path(environment_name: str, prefix: str, suffix: str) -> Path:
    configured_path = os.environ.get(environment_name)
    if configured_path:
        path = Path(configured_path).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
    temporary_root.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=temporary_root)
    os.close(descriptor)
    path = Path(name)
    path.unlink()
    return path


def start_web_server(work_dir: Path, environment: dict[str, str]) -> tuple[subprocess.Popen[str], str]:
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
        cwd=work_dir,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return server, f"http://127.0.0.1:{port}"


def wait_for_server(server: subprocess.Popen[str], base_url: str) -> None:
    deadline = time.monotonic() + 15
    while True:
        if server.poll() is not None:
            raise RuntimeError("CaptionCut 网页服务未能启动。")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, "CaptionCut 网页服务未返回成功状态。")
                require(b"CaptionCut" in response.read(), "网页响应不是 CaptionCut 编辑器。")
            return
        except (OSError, urllib.error.URLError):
            if time.monotonic() >= deadline:
                raise RuntimeError("等待 CaptionCut 网页服务启动超时。")
            time.sleep(0.05)


def capture_preview(
    source_srt: Path,
    work_dir: Path,
    screenshot: Path,
    downloaded_srt: Path,
    expected_cues: list[SubtitleCue],
    source_bytes: bytes,
    environment: dict[str, str],
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("网页截图需要安装 Playwright：pip install playwright") from error

    fixture_video = PROJECT_ROOT / "tests" / "fixtures" / "sample.mp4"
    require(fixture_video.is_file(), f"缺少网页预览视频样例：{fixture_video}")
    server, base_url = start_web_server(work_dir, environment)
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(
                    viewport={"width": 1280, "height": 900}, accept_downloads=True
                )
                browser_errors: list[str] = []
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
                page.locator("#videoFile").set_input_files(str(fixture_video))
                page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
                page.locator("#subtitleFile").set_input_files(str(source_srt))
                page.wait_for_function(
                    "() => document.querySelectorAll('#segments .segment').length === 3"
                )

                page.locator("#replaceOldText").fill("不存在的词语")
                page.locator("#replaceNewText").fill("新词")
                page.wait_for_function("() => !document.querySelector('#replaceFind').disabled")
                page.locator("#replaceFind").click()
                page.wait_for_function(
                    "() => document.querySelector('#replaceStatus').textContent.includes('没有找到包含该原词的字幕')"
                )
                require(
                    page.locator("#replaceHits .replace-hit").count() == 0,
                    "网页零命中预览不应显示可替换字幕。",
                )

                page.locator("#replaceOldText").fill(OLD_TEXT)
                page.locator("#replaceNewText").fill(NEW_TEXT)
                page.wait_for_function("() => !document.querySelector('#replaceFind').disabled")
                page.locator("#replaceFind").click()
                page.wait_for_function(
                    "() => document.querySelectorAll('#replaceHits .replace-hit').length === 2"
                )

                hits = page.locator("#replaceHits .replace-hit")
                require(
                    "第 1 条字幕 · 0.13–0.72 秒" in hits.nth(0).locator(".replace-hit-time").inner_text(),
                    "网页预览第一条命中的序号或时间码不正确。",
                )
                require(
                    "张小明说：张小明你好。" in hits.nth(0).locator(".replace-hit-diff").inner_text(),
                    "网页预览没有显示替换前的中文人名。",
                )
                require(
                    "张晓明说：张晓明你好。" in hits.nth(0).locator(".replace-hit-diff").inner_text(),
                    "网页预览没有显示替换后的中文人名。",
                )
                screenshot.parent.mkdir(parents=True, exist_ok=True)
                page.locator(".replace-panel").screenshot(path=str(screenshot))

                page.locator("#replaceApply").click()
                page.wait_for_function(
                    "expected => {"
                    "const actual = [...document.querySelectorAll('#segments .segment textarea')].map(input => input.value);"
                    "return JSON.stringify(actual) === JSON.stringify(expected);"
                    "}",
                    arg=[cue.text for cue in expected_cues],
                )
                page.wait_for_function(
                    "() => document.querySelector('#replaceStatus').textContent.includes('没有找到包含该原词的字幕')"
                )
                with page.expect_download(timeout=30_000) as download_info:
                    page.locator("#replaceExport").click()
                download = download_info.value
                require(
                    download.suggested_filename.lower().endswith(".srt"),
                    "网页导出的文件名不是 SRT。",
                )
                downloaded_srt.parent.mkdir(parents=True, exist_ok=True)
                download.save_as(str(downloaded_srt))
                require(
                    read_srt(downloaded_srt) == expected_cues,
                    "网页下载的 SRT 文本、多行内容或时间码不正确。",
                )
                require(
                    source_srt.read_bytes() == source_bytes,
                    "网页替换意外修改了输入字幕文件。",
                )
                require(not browser_errors, "网页浏览器发生错误：" + "; ".join(browser_errors))
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


def main() -> int:
    screenshot = artifact_path(
        "CAPTIONCUT_REPLACE_SMOKE_SCREENSHOT",
        "captioncut-subtitle-text-replace-preview-",
        ".png",
    )
    downloaded_srt = artifact_path(
        "CAPTIONCUT_REPLACE_SMOKE_DOWNLOAD",
        "captioncut-subtitle-text-replace-download-",
        ".srt",
    )
    operation_log = artifact_path(
        "CAPTIONCUT_REPLACE_SMOKE_LOG",
        "captioncut-subtitle-text-replace-",
        ".log",
    )
    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-text-replace-") as temporary:
        work_dir = Path(temporary)
        home_dir = work_dir / "home"
        environment = isolated_environment(home_dir)
        source_srt = work_dir / "原始字幕.srt"
        output_srt = work_dir / "替换字幕.srt"
        zero_hit_output = work_dir / "零命中字幕.srt"
        source_srt.write_text(SOURCE_TEXT, encoding="utf-8")
        original_bytes = source_srt.read_bytes()
        require(read_srt(source_srt) == SOURCE_CUES, "冒烟样例的字幕内容或时间码无效。")

        cli = [sys.executable, "-m", "captioncut", "replace", str(source_srt)]
        replacement = run(
            [
                *cli,
                "--find",
                OLD_TEXT,
                "--replace",
                NEW_TEXT,
                "--output",
                str(output_srt),
                "--yes",
            ],
            environment,
        )
        require("共命中 2 条字幕" in replacement.stdout, "CLI 命中条目数不正确。")
        require(output_srt.is_file(), "CLI 没有写出替换后的字幕文件。")
        require(
            read_srt(output_srt) == EXPECTED_CUES,
            "CLI 输出的字幕文本、多行内容、顺序或时间码不正确。",
        )
        require(source_srt.read_bytes() == original_bytes, "CLI 替换意外修改了输入字幕文件。")

        zero_hit = run(
            [
                *cli,
                "--find",
                "不存在的词语",
                "--replace",
                "新词",
                "--output",
                str(zero_hit_output),
                "--yes",
            ],
            environment,
        )
        require("共命中 0 条字幕" in zero_hit.stdout, "CLI 零命中预览结果不正确。")
        require(not zero_hit_output.exists(), "CLI 零命中时不应导出字幕文件。")
        require(source_srt.read_bytes() == original_bytes, "零命中操作修改了输入字幕文件。")

        capture_preview(
            source_srt,
            work_dir,
            screenshot,
            downloaded_srt,
            EXPECTED_CUES,
            original_bytes,
            environment,
        )

    require(screenshot.is_file() and screenshot.stat().st_size > 0, "网页预览截图未成功保存。")
    require(downloaded_srt.is_file(), "网页下载的 SRT 文件未成功保存。")
    log_lines = [
        "CLI：替换中文人名；校验多行文本、时间码、顺序和源文件。",
        "CLI：零命中不导出，源文件保持不变。",
        "浏览器：预览零命中和 2 条命中，应用替换并下载 SRT。",
        "浏览器：重读下载文件，校验文本、多行内容、时间码和未命中字幕。",
    ]
    operation_log.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    print("字幕文本替换冒烟通过：CLI 与网页预览、应用、SRT 下载和重读均通过。")
    print(f"操作记录：{operation_log}")
    print(f"网页替换预览截图：{screenshot}")
    print(f"网页下载字幕文件：{downloaded_srt}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, TimeoutError) as error:
        print(f"字幕文本替换冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
