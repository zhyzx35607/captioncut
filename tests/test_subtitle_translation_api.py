import json
import multiprocessing
import socket
import sys
import time
from http.client import HTTPConnection

import pytest

from captioncut.web import serve


def _serve_offline(port, workspace, attempted):
    def reject_outbound(event, args):
        if event in {"urllib.Request", "socket.getaddrinfo", "socket.connect"}:
            attempted.set()
            raise AssertionError("字幕校验不应发起网络请求")

    sys.addaudithook(reject_outbound)
    serve(port=port, workspace=workspace)


@pytest.fixture(scope="module")
def translation_api(tmp_path_factory):
    workspace = tmp_path_factory.mktemp("translation-api")
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    context = multiprocessing.get_context("spawn")
    attempted = context.Event()
    server = context.Process(target=_serve_offline, args=(port, workspace, attempted))
    server.start()
    client = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        deadline = time.monotonic() + 10
        while True:
            if not server.is_alive():
                pytest.fail("CaptionCut server exited before becoming ready")
            try:
                client.connect()
                break
            except ConnectionRefusedError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        yield client
    finally:
        client.close()
        server.terminate()
        server.join(timeout=10)
        assert not attempted.is_set(), "字幕校验尝试发起网络请求"


SAMPLE_CUE = {"start": 0, "end": 1, "text": "不应发送的字幕"}


@pytest.mark.parametrize(
    ("fields", "expected_error"),
    [
        ({}, "请先确认"),
        ({"consent": False}, "请先确认"),
        ({"consent": None}, "请先确认"),
        ({"consent": "true"}, "请先确认"),
        ({"consent": 1}, "请先确认"),
        ({"consent": True, "source_language": "unsupported"}, "请选择支持的字幕语言"),
        ({"consent": True, "target_language": "unsupported"}, "请选择支持的字幕语言"),
        ({"consent": True, "source_language": "en"}, "源语言与目标语言必须不同"),
        (
            {
                "consent": True,
                "segments": [SAMPLE_CUE, {"start": 1, "end": 2, "text": "中" * 167}],
            },
            "第 2 条字幕超过 500 字节",
        ),
    ],
    ids=[
        "missing", "false", "null", "string", "number",
        "source", "target", "same-language", "second-cue-501-utf8-bytes",
    ],
)
def test_translation_api_rejects_before_sending(translation_api, fields, expected_error):
    payload = {
        "segments": [SAMPLE_CUE],
        "source_language": "zh-CN",
        "target_language": "en",
        **fields,
    }
    translation_api.request(
        "POST", "/api/subtitles/translate",
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with translation_api.getresponse() as response:
        assert response.status == 400
        assert expected_error in json.load(response)["error"]
