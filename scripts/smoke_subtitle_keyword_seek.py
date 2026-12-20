#!/usr/bin/env python3
"""用真实 CLI、FFmpeg 与 Chromium 验证字幕关键词搜索和视频跳转。"""

from __future__ import annotations

import json
import os
import re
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

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
VIDEO_DURATION = 8
VIDEO_FILE = "keyword-seek-fixture.mp4"
SUBTITLE_FILE = "keyword-seek-fixture.srt"
SRT_TEXT = (
    "1\n"
    "00:00:00,500 --> 00:00:01,100\n"
    "夜航开始，ALPHA 在 Harbor 启程。\n\n"
    "2\n"
    "00:00:01,600 --> 00:00:02,200\n"
    "夜航继续；alpha 抵达灯塔。\n\n"
    "3\n"
    "00:00:02,600 --> 00:00:03,200\n"
    "中文对白：海风停了。\n\n"
    "4\n"
    "00:00:03,600 --> 00:00:04,200\n"
    "Only BETA remains at the harbor.\n\n"
    "5\n"
    "00:00:04,800 --> 00:00:05,400\n"
    "清晨结束。\n"
)
EXPECTED_MATCHES = {
    "夜航": [0, 1],
    "alpha": [0, 1],
    "月球": [],
}
SEGMENT_TEXTS = [
    "夜航开始，ALPHA 在 Harbor 启程。",
    "夜航继续；alpha 抵达灯塔。",
    "中文对白：海风停了。",
    "Only BETA remains at the harbor.",
    "清晨结束。",
]


class SmokeFailure(RuntimeError):
    """表示冒烟断言失败。"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)


def redact(value: str, temporary_root: Path, work_dir: Path | None = None) -> str:
    redacted = value.replace(str(PROJECT_ROOT), "<PROJECT_ROOT>")
    if work_dir is not None:
        redacted = redacted.replace(str(work_dir), "<TMPDIR>/smoke-work")
    redacted = redacted.replace(str(temporary_root), "$TMPDIR")
    return redacted


def command_text(command: list[str], temporary_root: Path, work_dir: Path) -> str:
    return redact(shlex.join(command), temporary_root, work_dir)


def run_command(
    command: list[str],
    *,
    environment: dict[str, str],
    transcript: list[str],
    temporary_root: Path,
    work_dir: Path,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    transcript.append(f"$ {command_text(command, temporary_root, work_dir)}")
    try:
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        transcript.append(f"Command could not complete: {redact(str(error), temporary_root, work_dir)}")
        raise SmokeFailure(f"命令无法完成：{Path(command[0]).name}。") from error

    stdout = redact(result.stdout, temporary_root, work_dir)
    stderr = redact(result.stderr, temporary_root, work_dir)
    transcript.append(f"exit code: {result.returncode}")
    transcript.append("stdout:")
    transcript.append(stdout.rstrip() or "<empty>")
    transcript.append("stderr:")
    transcript.append(stderr.rstrip() or "<empty>")
    return result


def make_environment(temporary_root: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["TMPDIR"] = str(temporary_root)
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def require_dependencies(transcript: list[str]) -> None:
    for executable in ("ffmpeg", "ffprobe"):
        path = shutil.which(executable)
        require(path is not None, f"缺少必需依赖 {executable}；本冒烟不会跳过。")
        transcript.append(f"required executable available: {executable}")

    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError as error:
        raise SmokeFailure("缺少必需的 Playwright Python 包；本冒烟不会跳过或安装浏览器。") from error
    transcript.append("required Python package available: Playwright")


def create_fixture(
    work_dir: Path,
    *,
    environment: dict[str, str],
    transcript: list[str],
    temporary_root: Path,
) -> tuple[Path, Path, bytes]:
    video_path = work_dir / VIDEO_FILE
    subtitle_path = work_dir / SUBTITLE_FILE
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    require(ffmpeg is not None and ffprobe is not None, "ffmpeg/ffprobe 依赖检查状态异常。")

    ffmpeg_result = run_command(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=640x360:r=24:d={VIDEO_DURATION}",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-y",
            str(video_path),
        ],
        environment=environment,
        transcript=transcript,
        temporary_root=temporary_root,
        work_dir=work_dir,
    )
    require(ffmpeg_result.returncode == 0, "ffmpeg 未能生成视频夹具；详细输出见证据日志。")
    require(video_path.is_file() and video_path.stat().st_size > 0, "ffmpeg 未生成有效视频文件。")

    ffprobe_result = run_command(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name",
            "-of",
            "json",
            str(video_path),
        ],
        environment=environment,
        transcript=transcript,
        temporary_root=temporary_root,
        work_dir=work_dir,
    )
    require(ffprobe_result.returncode == 0, "ffprobe 无法读取生成的视频夹具。")
    try:
        probe = json.loads(ffprobe_result.stdout)
        duration = float(probe["format"]["duration"])
        has_video = any(stream.get("codec_type") == "video" for stream in probe["streams"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise SmokeFailure("ffprobe 没有返回可验证的视频流和时长。") from error
    require(has_video, "生成的夹具没有视频流。")
    require(duration >= 5.5, f"生成的视频过短（{duration:.3f} 秒），无法验证目标字幕跳转。")

    subtitle_path.write_text(SRT_TEXT, encoding="utf-8", newline="\n")
    original_srt_bytes = subtitle_path.read_bytes()
    require(len(SEGMENT_TEXTS) == len(EXPECTED_MATCHES["夜航"]) + 3, "内部夹具定义不一致。")
    transcript.append(f"fixture verified: {len(SEGMENT_TEXTS)} SRT cues, {duration:.3f}s video")
    return video_path, subtitle_path, original_srt_bytes


def command_search(
    subtitle_path: Path,
    query: str,
    *,
    environment: dict[str, str],
    transcript: list[str],
    temporary_root: Path,
    work_dir: Path,
) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        "-m",
        "captioncut",
        "subtitle-search",
        str(subtitle_path),
        query,
    ]
    result = run_command(
        command,
        environment=environment,
        transcript=transcript,
        temporary_root=temporary_root,
        work_dir=work_dir,
    )
    require(
        result.returncode == 0,
        f"subtitle-search 命令失败（退出码 {result.returncode}，查询 {query!r}）；详见证据日志。",
    )
    return result


def find_json_matches(output: str) -> list[dict[str, object]] | None:
    try:
        value = json.loads(output)
    except json.JSONDecodeError:
        return None
    if isinstance(value, dict) and isinstance(value.get("matches"), list):
        matches = value["matches"]
        if all(isinstance(match, dict) for match in matches):
            return matches
    return None


def verify_cli_result(query: str, output: str, expected_indices: list[int]) -> None:
    require(output.strip() != "", f"CLI 查询 {query!r} 没有输出搜索结果或零命中说明。")
    json_matches = find_json_matches(output)
    if json_matches is not None:
        try:
            actual_indices = [int(match["index"]) for match in json_matches]
        except (KeyError, TypeError, ValueError) as error:
            raise SmokeFailure(f"CLI 查询 {query!r} 的 JSON 匹配项缺少有效 index。") from error
        require(
            actual_indices == expected_indices,
            f"CLI 查询 {query!r} 的命中序号不正确：{actual_indices!r}。",
        )
        return

    if not expected_indices:
        no_match_message = re.search(
            r"没有|未找到|无(?:匹配|命中|结果)|\b0\s*(?:条|matches?|results?)",
            output,
            re.IGNORECASE,
        )
        require(no_match_message is not None, f"CLI 查询 {query!r} 没有明确报告零命中。")
        require(
            not any(text in output for text in SEGMENT_TEXTS),
            f"CLI 查询 {query!r} 声称无结果，但输出了夹具字幕。",
        )
        return

    expected_texts = [SEGMENT_TEXTS[index] for index in expected_indices]
    unexpected_texts = [
        text for index, text in enumerate(SEGMENT_TEXTS) if index not in expected_indices
    ]
    missing_texts = [text for text in expected_texts if text not in output]
    leaked_texts = [text for text in unexpected_texts if text in output]
    require(not missing_texts, f"CLI 查询 {query!r} 没有列出全部预期字幕文本。")
    require(not leaked_texts, f"CLI 查询 {query!r} 列出了未匹配字幕文本。")


def start_server(
    work_dir: Path, environment: dict[str, str], output_file: Path
) -> tuple[subprocess.Popen[bytes], str, object]:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]

    output_handle = output_file.open("wb")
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
        stdout=output_handle,
        stderr=subprocess.STDOUT,
    )
    return server, f"http://127.0.0.1:{port}", output_handle


def wait_for_server(server: subprocess.Popen[bytes], base_url: str) -> None:
    deadline = time.monotonic() + 20
    while True:
        if server.poll() is not None:
            raise SmokeFailure("CaptionCut serve 在就绪前退出。")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, "CaptionCut serve 首页返回非 200 状态。")
                require(b"CaptionCut" in response.read(), "serve 首页不是 CaptionCut 编辑器。")
            return
        except (OSError, urllib.error.URLError):
            if time.monotonic() >= deadline:
                raise SmokeFailure("等待 CaptionCut serve 就绪超时。")
            time.sleep(0.05)


def stop_server(server: subprocess.Popen[bytes]) -> None:
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def wait_for_search(page, query: str, count: int) -> None:
    if count:
        page.wait_for_function(
            "() => document.querySelector('#captionSearchStatus').textContent.includes('命中 "
            + str(count)
            + " 条')"
        )
        return
    page.wait_for_function(
        "() => document.querySelector('#captionSearchStatus').textContent.includes('未找到')"
    )


def verify_browser_search(page, query: str, expected_indices: list[int]) -> None:
    page.locator("#captionSearchInput").fill(query)
    wait_for_search(page, query, len(expected_indices))
    results = page.locator("#captionSearchResults .caption-search-result")
    actual_indices = results.evaluate_all("rows => rows.map(row => Number(row.dataset.index))")
    require(
        actual_indices == expected_indices,
        f"网页查询 {query!r} 的命中序号错误：{actual_indices!r}，预期 {expected_indices!r}。",
    )
    actual_texts = [
        results.nth(position).locator(".caption-search-text").inner_text()
        for position in range(results.count())
    ]
    expected_texts = [SEGMENT_TEXTS[index] for index in expected_indices]
    require(actual_texts == expected_texts, f"网页查询 {query!r} 的结果字幕内容不正确。")
    segment_indices = page.locator("#segments .segment.is-search-match").evaluate_all(
        "rows => rows.map(row => Number(row.dataset.index))"
    )
    require(
        segment_indices == expected_indices,
        f"网页查询 {query!r} 的字幕列表高亮错误：{segment_indices!r}。",
    )


def run_browser_flow(
    video_path: Path,
    subtitle_path: Path,
    original_srt_bytes: bytes,
    work_dir: Path,
    evidence_dir: Path,
    *,
    environment: dict[str, str],
    transcript: list[str],
    temporary_root: Path,
) -> None:
    from playwright.sync_api import sync_playwright

    server_output_path = work_dir / "server-output.log"
    server, base_url, server_output = start_server(work_dir, environment, server_output_path)
    browser = None
    playwright_context = None
    try:
        wait_for_server(server, base_url)
        try:
            playwright_context = sync_playwright()
            playwright = playwright_context.start()
            browser = playwright.chromium.launch(headless=True)
        except Exception as error:
            raise SmokeFailure(
                "Playwright Chromium 无法启动；请先准备真实浏览器，此冒烟不会安装浏览器。"
            ) from error

        browser_errors: list[str] = []
        page = browser.new_page(viewport={"width": 1360, "height": 1000})
        page.set_default_timeout(15000)
        page.on(
            "console",
            lambda message: browser_errors.append(f"console: {message.text}")
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
        page.on(
            "response",
            lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}")
            if response.status >= 500
            else None,
        )
        page.goto(base_url, wait_until="domcontentloaded")
        page.locator("#videoFile").set_input_files(str(video_path))
        page.wait_for_function("() => document.querySelector('#video').readyState >= 2")
        page.locator("#subtitleFile").set_input_files(str(subtitle_path))
        page.wait_for_function(
            f"() => document.querySelectorAll('#segments .segment').length === {len(SEGMENT_TEXTS)}"
        )

        for query, expected_indices in EXPECTED_MATCHES.items():
            verify_browser_search(page, query, expected_indices)

        chinese_query = "夜航"
        verify_browser_search(page, chinese_query, EXPECTED_MATCHES[chinese_query])
        second_result = page.locator('.caption-search-result[data-index="1"]')
        second_result.click()
        page.wait_for_function(
            "() => Math.abs(document.querySelector('#video').currentTime - 1.6) < 0.1"
        )
        actual_time = page.locator("#video").evaluate("video => video.currentTime")
        require(abs(actual_time - 1.6) < 0.1, f"点击第二条命中后播放位置错误：{actual_time:.3f} 秒。")
        current_segments = page.locator("#segments .segment.is-search-current").evaluate_all(
            "rows => rows.map(row => Number(row.dataset.index))"
        )
        require(current_segments == [1], f"第二条命中没有正确高亮：{current_segments!r}。")
        require(
            second_result.get_attribute("aria-pressed") == "true",
            "第二条搜索结果没有标记为当前结果。",
        )

        page.screenshot(path=str(evidence_dir / "keyword-search-results.png"), full_page=True)

        page.locator("#captionSearchInput").fill("")
        page.wait_for_function(
            "() => document.querySelector('#captionSearchStatus').textContent.includes('输入关键词搜索字幕')"
        )
        require(
            page.locator("#captionSearchResults .caption-search-result").count() == 0,
            "清空查询后仍显示搜索结果。",
        )
        segment_rows = page.locator("#segments .segment")
        require(segment_rows.count() == len(SEGMENT_TEXTS), "清空查询后没有恢复完整字幕列表。")
        restored_texts = segment_rows.locator("textarea").evaluate_all(
            "inputs => inputs.map(input => input.value)"
        )
        require(restored_texts == SEGMENT_TEXTS, "清空查询后字幕列表文本或顺序发生变化。")
        require(
            page.locator("#segments .segment.is-search-match, #segments .segment.is-search-current").count()
            == 0,
            "清空查询后字幕搜索高亮没有清除。",
        )
        page.screenshot(path=str(evidence_dir / "keyword-search-cleared.png"), full_page=True)
        require(subtitle_path.read_bytes() == original_srt_bytes, "网页搜索或跳转修改了原始 SRT 字节。")
        require(not browser_errors, "真实 Chromium 页面产生错误：" + "；".join(browser_errors))
        transcript.append("browser assertions passed: Chinese/English/no-hit, seek, highlight, clear, immutable SRT")
    finally:
        try:
            if browser is not None:
                browser.close()
        finally:
            try:
                if playwright_context is not None:
                    playwright_context.__exit__(None, None, None)
            finally:
                stop_server(server)
                server_output.close()
                if server_output_path.is_file():
                    server_log = server_output_path.read_text(encoding="utf-8", errors="replace")
                    transcript.append("serve output:")
                    transcript.append(redact(server_log.rstrip() or "<empty>", temporary_root, work_dir))


def main() -> int:
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
    temporary_root.mkdir(parents=True, exist_ok=True)
    evidence_dir = Path(
        tempfile.mkdtemp(prefix="captioncut-keyword-seek-evidence-", dir=temporary_root)
    )
    transcript: list[str] = ["CaptionCut subtitle keyword seek smoke evidence", ""]
    outcome = 0
    try:
        require_dependencies(transcript)
        with tempfile.TemporaryDirectory(prefix="captioncut-keyword-seek-", dir=temporary_root) as work:
            work_dir = Path(work)
            environment = make_environment(temporary_root)
            video_path, subtitle_path, original_srt_bytes = create_fixture(
                work_dir,
                environment=environment,
                transcript=transcript,
                temporary_root=temporary_root,
            )

            for query, expected_indices in EXPECTED_MATCHES.items():
                result = command_search(
                    subtitle_path,
                    query,
                    environment=environment,
                    transcript=transcript,
                    temporary_root=temporary_root,
                    work_dir=work_dir,
                )
                verify_cli_result(query, result.stdout, expected_indices)
                require(subtitle_path.read_bytes() == original_srt_bytes, "CLI 搜索修改了原始 SRT 字节。")
                transcript.append(f"CLI assertions passed for query {query!r}: {len(expected_indices)} match(es)")

            run_browser_flow(
                video_path,
                subtitle_path,
                original_srt_bytes,
                work_dir,
                evidence_dir,
                environment=environment,
                transcript=transcript,
                temporary_root=temporary_root,
            )
            transcript.append("PASS: all subtitle keyword seek smoke assertions passed")
    except Exception as error:
        outcome = 1
        transcript.append(f"FAIL: {redact(str(error), temporary_root)}")
        print(f"FAIL: {redact(str(error), temporary_root)}", file=sys.stderr)
    finally:
        log_path = evidence_dir / "commands.txt"
        log_path.write_text("\n".join(transcript).rstrip() + "\n", encoding="utf-8")
        print(f"Evidence directory: {evidence_dir}")
    return outcome


if __name__ == "__main__":
    raise SystemExit(main())
