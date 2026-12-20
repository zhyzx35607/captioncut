#!/usr/bin/env python3
"""验证双语字幕重叠投影的 CLI 和网页导出流程。"""

from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import SubtitleCue, parse_srt  # noqa: E402

PRIMARY_SRT = (
    "1\n00:00:01,000 --> 00:00:03,000\n主字幕甲\n\n"
    "2\n00:00:03,200 --> 00:00:04,800\n主字幕乙\n\n"
    "3\n00:00:06,000 --> 00:00:07,200\n未配对的主字幕丙\n"
)
SECONDARY_SRT = (
    "1\n00:00:00,900 --> 00:00:01,500\n辅助甲一\n\n"
    "2\n00:00:01,600 --> 00:00:02,400\n辅助甲二\n\n"
    "3\n00:00:03,000 --> 00:00:03,700\n辅助乙一\n\n"
    "4\n00:00:04,000 --> 00:00:04,900\n辅助乙二\n\n"
    "5\n00:00:05,000 --> 00:00:05,500\n孤立的辅助字幕\n"
)
EXPECTED_CUES = [
    SubtitleCue(1, 3, "主字幕甲\n辅助甲一\n辅助甲二"),
    SubtitleCue(3.2, 4.8, "主字幕乙\n辅助乙一\n辅助乙二"),
    SubtitleCue(6, 7.2, "未配对的主字幕丙"),
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_environment(temporary: Path) -> dict[str, str]:
    home = temporary / "home"
    home.mkdir()
    environment = os.environ.copy()
    environment.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "PYTHONUTF8": "1",
            "TMPDIR": str(temporary),
        }
    )
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def run(
    command: list[str], environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        cwd=PROJECT_ROOT,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def start_server(
    work_dir: Path, environment: dict[str, str]
) -> tuple[subprocess.Popen[str], str]:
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
            raise RuntimeError("CaptionCut web server exited before becoming ready.")
        try:
            with urllib.request.urlopen(base_url, timeout=1) as response:
                require(response.status == 200, "CaptionCut web server returned an error.")
                require(b"CaptionCut" in response.read(), "Unexpected server page.")
            return
        except (OSError, urllib.error.URLError):
            if time.monotonic() >= deadline:
                raise RuntimeError("Timed out waiting for CaptionCut web server.")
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


def exercise_cli(
    primary_path: Path,
    secondary_path: Path,
    output_path: Path,
    environment: dict[str, str],
) -> None:
    result = run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "bilingual-align",
            str(primary_path),
            "--secondary-subtitles",
            str(secondary_path),
            "--overlap-output",
            str(output_path),
        ],
        environment,
    )
    require(
        "重叠配对主字幕：2 条；未匹配主字幕：1 条。" in result.stdout,
        f"CLI overlap report is incorrect:\n{result.stdout}",
    )
    require(
        parse_srt(output_path.read_text(encoding="utf-8")) == EXPECTED_CUES,
        "CLI overlap output changed primary timing, text, or overlap projection.",
    )
    require(
        "孤立的辅助字幕" not in output_path.read_text(encoding="utf-8"),
        "CLI overlap output included the isolated secondary cue.",
    )


def exercise_browser(
    temporary: Path,
    environment: dict[str, str],
    primary_path: Path,
    secondary_path: Path,
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError("Browser smoke requires Playwright: pip install playwright") from error

    server, base_url = start_server(temporary, environment)
    try:
        wait_for_server(server, base_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(accept_downloads=True)
                page_errors: list[str] = []
                console_errors: list[str] = []
                http_errors: list[str] = []
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.on(
                    "console",
                    lambda message: console_errors.append(message.text)
                    if message.type == "error"
                    else None,
                )
                page.on(
                    "response",
                    lambda response: http_errors.append(
                        f"HTTP {response.status} {response.request.method} {response.url}"
                    )
                    if response.status >= 500
                    else None,
                )
                page.goto(base_url, wait_until="domcontentloaded")
                primary_input = page.locator("#bilingual-overlap-primary")
                secondary_input = page.locator("#bilingual-overlap-secondary")
                run_button = page.locator("#bilingual-overlap-run")
                status = page.locator("#bilingual-overlap-status")
                download_link = page.locator("#bilingual-overlap-download")

                primary_input.set_input_files(str(primary_path))
                secondary_input.set_input_files(str(secondary_path))
                expect(run_button).to_be_enabled()
                run_button.click()
                expect(status).to_have_text(
                    "生成完成：3 条输出字幕，1 条主字幕未匹配辅助字幕。",
                    timeout=15000,
                )
                expect(download_link).to_be_visible()
                with page.expect_download() as download_info:
                    download_link.click()
                download = download_info.value
                downloaded_path = temporary / download.suggested_filename
                download.save_as(downloaded_path)
                downloaded_bytes = downloaded_path.read_bytes()
                downloaded_cues = parse_srt(downloaded_bytes.decode("utf-8-sig"))
                require(
                    downloaded_cues == EXPECTED_CUES,
                    f"Browser overlap output changed primary timing, text, or projection: {downloaded_cues!r}",
                )
                require(
                    "孤立的辅助字幕" not in downloaded_bytes.decode("utf-8-sig"),
                    "Browser overlap output included the isolated secondary cue.",
                )

                download_url = urllib.parse.urljoin(base_url, download_link.get_attribute("href"))
                with urllib.request.urlopen(download_url, timeout=10) as response:
                    require(response.status == 200, "Browser SRT download endpoint returned an error.")
                    fetched_bytes = response.read()
                require(
                    fetched_bytes == downloaded_bytes,
                    "Browser download and direct SRT response bytes differ.",
                )
                require(not console_errors, "Browser console errors:\n" + "\n".join(console_errors))
                require(not page_errors, "Browser page errors:\n" + "\n".join(page_errors))
                require(not http_errors, "Browser HTTP 5xx errors:\n" + "\n".join(http_errors))
            finally:
                browser.close()
    finally:
        stop_server(server)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError as error:
        raise RuntimeError("Browser smoke requires Playwright: pip install playwright") from error

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="captioncut-bilingual-subtitles-", dir=temporary_root
    ) as directory:
        temporary = Path(directory)
        environment = make_environment(temporary)
        primary_path = temporary / "primary.srt"
        secondary_path = temporary / "secondary.srt"
        primary_path.write_text(PRIMARY_SRT, encoding="utf-8")
        secondary_path.write_text(SECONDARY_SRT, encoding="utf-8")
        original_hashes = {
            primary_path: sha256(primary_path),
            secondary_path: sha256(secondary_path),
        }

        exercise_cli(
            primary_path,
            secondary_path,
            temporary / "cli-overlap.srt",
            environment,
        )
        require(
            {path: sha256(path) for path in original_hashes} == original_hashes,
            "CLI overlap export modified an input subtitle.",
        )
        exercise_browser(temporary, environment, primary_path, secondary_path)
        require(
            {path: sha256(path) for path in original_hashes} == original_hashes,
            "Web overlap export modified an input subtitle.",
        )

    print("Bilingual subtitle smoke passed: CLI and browser overlap exports preserve inputs.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, TimeoutError) as error:
        print(f"Bilingual subtitle smoke failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
