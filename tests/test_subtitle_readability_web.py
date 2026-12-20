from __future__ import annotations

import json
import multiprocessing
import socket
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from typing import Iterator


def _serve(port: int, workspace: str) -> None:
    from captioncut import web

    web.serve(port=port, workspace=workspace)


@contextmanager
def _running_server(workspace: Path) -> Iterator[str]:
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]

    context = multiprocessing.get_context("spawn")
    server = context.Process(
        target=_serve,
        args=(port, str(workspace)),
    )
    server.start()
    try:
        deadline = time.monotonic() + 10
        while True:
            if not server.is_alive():
                raise AssertionError("CaptionCut server exited before becoming ready")
            try:
                client = HTTPConnection("127.0.0.1", port, timeout=1)
                try:
                    client.request("GET", "/")
                    with client.getresponse() as response:
                        assert response.status == 200
                        response.read()
                finally:
                    client.close()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        if server.is_alive():
            server.terminate()
        server.join(timeout=10)
        assert not server.is_alive()


def _long_line_srt() -> str:
    return "1\n00:00:00,000 --> 00:00:01,000\n" + "X" * 43 + "\n"


def _wrapped_long_line_srt() -> str:
    return "1\n00:00:00,000 --> 00:00:01,000\n" + "X" * 42 + "\nX\n"


def test_readability_api_uses_real_logic_and_returns_changed_body_line_count(tmp_path: Path) -> None:
    content = _long_line_srt()
    with _running_server(tmp_path / "workspace") as base_url:
        host, port_text = base_url.removeprefix("http://").split(":")
        client = HTTPConnection(host, int(port_text), timeout=5)
        try:
            client.request(
                "POST",
                "/api/subtitles/readability",
                body=json.dumps({"content": content, "max_chars": 42}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with client.getresponse() as response:
                payload = json.loads(response.read())
                assert response.status == 200
        finally:
            client.close()
        assert payload == {"srt": _wrapped_long_line_srt(), "changed_lines": 1}


def test_readability_ui_uploads_srt_and_displays_real_result(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    source = tmp_path / "long-line.srt"
    source.write_text(_long_line_srt(), encoding="utf-8")
    with _running_server(tmp_path / "workspace") as base_url:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            console_errors: list[str] = []
            page_errors: list[str] = []
            server_errors: list[str] = []
            try:
                page = browser.new_page()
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
                before = page.locator("#srt-readability-before")
                after = page.locator("#srt-readability-after")
                status = page.locator("#srt-readability-status")
                submit = page.locator("#srt-readability-submit")

                page.locator("#srt-readability-file").set_input_files(str(source))
                expect(before).to_have_value(_long_line_srt())
                expect(submit).to_be_enabled()
                with page.expect_response(
                    lambda response: response.url.endswith("/api/subtitles/readability")
                    and response.request.method == "POST"
                ) as readability_response:
                    submit.click()
                response = readability_response.value
                assert response.status == 200
                assert response.json() == {
                    "srt": _wrapped_long_line_srt(),
                    "changed_lines": 1,
                }
                expect(after).to_have_value(_wrapped_long_line_srt())
                expect(status).to_contain_text("拆分了 1 行字幕正文")
                assert not console_errors, "浏览器 console.error: " + "; ".join(console_errors)
                assert not page_errors, "浏览器 pageerror: " + "; ".join(page_errors)
                assert not server_errors, "HTTP 5xx: " + "; ".join(server_errors)
            finally:
                browser.close()
