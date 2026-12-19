from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

SOURCE_SRT = (
    "11\n00:00:50,000 --> 00:00:55,000\n区间之前\n\n"
    "22\n00:00:58,000 --> 00:01:00,000\n恰好结束于起点\n\n"
    "37\n00:00:59,000 --> 00:01:02,000\n跨越起点\n保留第二行\n\n"
    "49\n00:01:03,000 --> 00:01:05,000\n完整位于区间内\n\n"
    "58\n00:01:08,000 --> 00:01:12,000\n跨越终点\n\n"
    "76\n00:01:10,000 --> 00:01:13,000\n恰好开始于终点\n\n"
    "91\n00:01:15,000 --> 00:01:18,000\n区间之后\n"
)
EXPECTED_SRT = (
    "1\n00:00:00,000 --> 00:00:02,000\n跨越起点\n保留第二行\n\n"
    "2\n00:00:03,000 --> 00:00:05,000\n完整位于区间内\n\n"
    "3\n00:00:08,000 --> 00:00:10,000\n跨越终点\n"
)


def test_web_excerpt_matches_installed_cli_and_preserves_source_after_errors() -> None:
    from playwright.sync_api import expect, sync_playwright

    assert shutil.which("captioncut"), "PATH 中必须有已安装的 captioncut。"
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    evidence_name = os.environ.get("CAPTIONCUT_EXCERPT_EVIDENCE_DIR")
    evidence_dir = Path(evidence_name).resolve() if evidence_name else None
    if evidence_dir:
        assert evidence_dir.is_relative_to(temporary_root), "浏览器证据必须位于 TMPDIR 内。"
        evidence_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="captioncut-excerpt-web-", dir=temporary_root) as temporary:
        work_dir = Path(temporary)
        source = work_dir / "原始字幕.srt"
        original = ("\ufeff" + SOURCE_SRT.replace("\n", "\r\n")).encode("utf-8")
        source.write_bytes(original)
        home_dir = work_dir / "home"
        home_dir.mkdir()
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.update(
            HOME=str(home_dir), XDG_CONFIG_HOME=str(home_dir / ".config"),
            TMPDIR=str(work_dir), PYTHONUTF8="1",
        )
        cli_output = work_dir / "cli-excerpt.srt"
        result = subprocess.run(
            [
                "captioncut", "subtitle-excerpt", str(source), "--start", "00:01:00,000",
                "--end", "00:01:10,000", "--output", str(cli_output),
            ],
            cwd=work_dir,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert cli_output.read_bytes() == EXPECTED_SRT.encode("utf-8")

        with socket.socket() as port_socket:
            port_socket.bind(("127.0.0.1", 0))
            port = port_socket.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"
        workspace = work_dir / "server-workspace"
        log_dir = evidence_dir or work_dir
        console_errors: list[str] = []
        page_errors: list[str] = []
        server_errors: list[str] = []
        with (log_dir / "server.log").open("w", encoding="utf-8") as server_log:
            server = subprocess.Popen(
                [
                    "captioncut", "serve", "--host", "127.0.0.1", "--port", str(port),
                    "--workspace", str(workspace),
                ],
                cwd=work_dir,
                env=environment,
                stdout=server_log,
                stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 15
                while True:
                    assert server.poll() is None, "CaptionCut 服务在就绪前退出。"
                    try:
                        with urllib.request.urlopen(base_url, timeout=1) as response:
                            assert response.status == 200
                        break
                    except (OSError, urllib.error.URLError):
                        if time.monotonic() >= deadline:
                            raise AssertionError("等待 CaptionCut 服务就绪超时。")
                        time.sleep(0.05)

                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    page = None
                    try:
                        page = browser.new_page(accept_downloads=True)
                        page.on(
                            "console",
                            lambda message: console_errors.append(message.text)
                            if message.type == "error" else None,
                        )
                        page.on("pageerror", lambda error: page_errors.append(str(error)))
                        page.on(
                            "response",
                            lambda response: server_errors.append(f"{response.status} {response.url}")
                            if response.status >= 500 else None,
                        )
                        page.goto(base_url, wait_until="domcontentloaded")
                        status = page.locator("#srt-excerpt-status")
                        preview = page.locator("#srt-excerpt-preview")
                        expect(preview).to_have_attribute("readonly", "")
                        start = page.locator("#srt-excerpt-start")
                        end = page.locator("#srt-excerpt-end")
                        submit = page.locator("#srt-excerpt-submit")
                        page.locator("#srt-excerpt-input").set_input_files(str(source))
                        expect(status).to_contain_text(re.compile(r"7\s*条"))
                        assert page.locator("#videoFile").input_value() == ""
                        start.fill("00:01:00,000")
                        end.fill("00:01:10,000")
                        with page.expect_response(
                            lambda response: response.url.endswith("/api/subtitles/excerpt")
                            and response.request.method == "POST"
                        ) as excerpt_response:
                            submit.click()
                        response = excerpt_response.value
                        assert response.status == 200
                        payload = response.json()
                        original_segments = json.loads(response.request.post_data)["segments"]
                        assert len(original_segments) == 7
                        assert original_segments[2]["start"] == 59
                        assert original_segments[2]["text"] == "跨越起点\n保留第二行"
                        assert payload["count"] == 3
                        assert payload["duration"] == 10
                        assert payload["segments"] == [
                            {"start": 0, "end": 2, "text": "跨越起点\n保留第二行"},
                            {"start": 3, "end": 5, "text": "完整位于区间内"},
                            {"start": 8, "end": 10, "text": "跨越终点"},
                        ]
                        assert payload["srt"].encode("utf-8") == cli_output.read_bytes()
                        expect(status).to_contain_text(re.compile(r"3\s*条"))
                        expect(status).to_contain_text(re.compile(r"10(?:\.0+)?\s*秒"))
                        expect(preview).to_have_value(EXPECTED_SRT)
                        with page.expect_download() as download_info:
                            page.locator("#srt-excerpt-download").click()
                        download = download_info.value
                        assert download.suggested_filename.endswith(".srt")
                        downloaded = work_dir / "downloaded.srt"
                        download.save_as(downloaded)
                        assert downloaded.read_bytes() == cli_output.read_bytes()
                        assert source.read_bytes() == original
                        if evidence_dir:
                            page.screenshot(path=str(evidence_dir / "excerpt-preview.png"), full_page=True)
                            (evidence_dir / "excerpt.srt").write_bytes(downloaded.read_bytes())

                        generated_files = {path: path.read_bytes() for path in workspace.rglob("*.srt")}
                        start.fill("00:01:10,000")
                        end.fill("00:01:00,000")
                        submit.click()
                        expect(status).to_contain_text(re.compile(r"结束|开始|区间"))
                        expect(status).to_contain_text(re.compile(r"大于|晚于|早于|错误|无效"))
                        assert source.read_bytes() == original
                        assert {path: path.read_bytes() for path in workspace.rglob("*.srt")} == generated_files

                        start.fill("00:02:00,000")
                        end.fill("00:02:10,000")
                        submit.click()
                        expect(status).to_contain_text(re.compile(r"没有|无|未"))
                        expect(status).to_contain_text("字幕")
                        expect(preview).to_have_value("")
                        expect(page.locator("#srt-excerpt-download")).to_be_hidden()
                        assert source.read_bytes() == original
                        assert {path: path.read_bytes() for path in workspace.rglob("*.srt")} == generated_files

                        start.fill("00:01:00,000")
                        end.fill("00:01:10,000")
                        with page.expect_response(
                            lambda response: response.url.endswith("/api/subtitles/excerpt")
                            and response.request.method == "POST"
                        ) as repeated_response:
                            submit.click()
                        response = repeated_response.value
                        assert response.status == 200
                        assert json.loads(response.request.post_data)["segments"] == original_segments
                        assert response.json()["srt"].encode("utf-8") == cli_output.read_bytes()
                        expect(preview).to_have_value(EXPECTED_SRT)
                        assert source.read_bytes() == original
                        assert console_errors == []
                        assert page_errors == []
                        assert server_errors == []
                    finally:
                        try:
                            if evidence_dir:
                                (evidence_dir / "browser-errors.json").write_text(
                                    json.dumps(
                                        {"console_errors": console_errors, "page_errors": page_errors, "server_errors": server_errors},
                                        ensure_ascii=False, indent=2,
                                    ) + "\n",
                                    encoding="utf-8",
                                )
                                if page is not None:
                                    page.screenshot(path=str(evidence_dir / "final-page.png"), full_page=True)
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
