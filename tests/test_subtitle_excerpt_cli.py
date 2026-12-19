from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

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


def run_cli(arguments: list[str], work_dir: Path) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("captioncut")
    assert executable is not None, "PATH 中必须安装 captioncut；不使用源码 PYTHONPATH 替身。"
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.update(HOME=str(work_dir / "home"), TMPDIR=str(work_dir), PYTHONUTF8="1")
    return subprocess.run(
        [executable, "subtitle-excerpt", *arguments],
        cwd=work_dir,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


@pytest.fixture
def excerpt_workspace() -> Path:
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    with tempfile.TemporaryDirectory(prefix="captioncut-excerpt-cli-", dir=temporary_root) as temporary:
        work_dir = Path(temporary)
        (work_dir / "home").mkdir()
        yield work_dir


def test_subtitle_excerpt_cli_clamps_boundaries_and_reindexes_cues(excerpt_workspace: Path) -> None:
    source = excerpt_workspace / "原始字幕.srt"
    original = ("\ufeff" + SOURCE_SRT.replace("\n", "\r\n")).encode("utf-8")
    source.write_bytes(original)
    output = excerpt_workspace / "截取.srt"

    result = run_cli(
        [
            str(source), "--start", "00:01:00,000", "--end", "00:01:10,000",
            "--output", str(output),
        ],
        excerpt_workspace,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert output.read_bytes() == EXPECTED_SRT.encode("utf-8")
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("start", "end", "expected_error"),
    [
        ("00:01:10,000", "00:01:00,000", "结束时间必须大于开始时间"),
        ("00:01:00,000", "00:01:00,000", "结束时间必须大于开始时间"),
        ("不是时间", "00:01:10,000", "开始时间必须是非负有限秒数"),
        ("-1", "10", "开始时间必须是非负有限秒数"),
        ("00:02:00,000", "00:02:10,000", "没有具有正时长交集的字幕"),
    ],
)
def test_subtitle_excerpt_cli_errors_are_chinese_and_create_no_output(
    excerpt_workspace: Path, start: str, end: str, expected_error: str
) -> None:
    source = excerpt_workspace / "原始字幕.srt"
    original = ("\ufeff" + SOURCE_SRT.replace("\n", "\r\n")).encode("utf-8")
    source.write_bytes(original)
    output = excerpt_workspace / "尚未创建" / "无效结果.srt"

    result = run_cli(
        [str(source), "--start", start, "--end", end, "--output", str(output)],
        excerpt_workspace,
    )

    message = result.stdout + result.stderr
    assert result.returncode != 0
    assert expected_error in message
    assert "Traceback" not in message
    assert not output.parent.exists()
    assert source.read_bytes() == original


def test_subtitle_excerpt_cli_refuses_existing_output(excerpt_workspace: Path) -> None:
    source = excerpt_workspace / "原始字幕.srt"
    original = ("\ufeff" + SOURCE_SRT.replace("\n", "\r\n")).encode("utf-8")
    source.write_bytes(original)
    output = excerpt_workspace / "已有结果.srt"
    protected = b"existing output must not be overwritten\r\n"
    output.write_bytes(protected)

    result = run_cli(
        [str(source), "--start", "60", "--end", "70", "--output", str(output)],
        excerpt_workspace,
    )

    message = result.stdout + result.stderr
    assert result.returncode != 0
    assert "输出文件已存在" in message
    assert "Traceback" not in message
    assert output.read_bytes() == protected
    assert source.read_bytes() == original


def test_subtitle_excerpt_cli_rejects_input_as_output(excerpt_workspace: Path) -> None:
    source = excerpt_workspace / "原始字幕.srt"
    original = ("\ufeff" + SOURCE_SRT.replace("\n", "\r\n")).encode("utf-8")
    source.write_bytes(original)

    result = run_cli(
        [str(source), "--start", "60", "--end", "70", "--output", str(source)],
        excerpt_workspace,
    )

    message = result.stdout + result.stderr
    assert result.returncode != 0
    assert re.search(r"[\u3400-\u9fff]", message), message
    assert "Traceback" not in message
    assert source.read_bytes() == original
