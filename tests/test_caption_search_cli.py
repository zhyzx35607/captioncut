from __future__ import annotations

import re
from pathlib import Path

from captioncut.cli import main


SOURCE_TEXT = (
    "1\n00:00:03,000 --> 00:00:04,125\n找到 alpha：较晚\n\n"
    "2\n00:00:01,000 --> 00:00:01,500\n找到 ALPHA：较早\n\n"
    "3\n00:00:01,000 --> 00:00:01,750\n找到 alpha：同起点后录入\n\n"
    "4\n00:00:02,000 --> 00:00:02,500\n无关字幕\n\n"
    "5\n00:00:00,500 --> 00:00:00,750\n多行字幕第一行\nalpha：最早\n"
)


def test_subtitle_search_cli_prints_source_numbers_times_and_stable_order(
    tmp_path: Path, capsys
) -> None:
    source = tmp_path / "字幕.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")

    result = main(["subtitle-search", str(source), "alpha"])

    output = capsys.readouterr().out
    assert result == 0
    assert source.read_text(encoding="utf-8") == SOURCE_TEXT
    _assert_source_number_order(output, [5, 2, 3, 1])
    _assert_text_order(
        output,
        [
            "最早",
            "较早",
            "同起点后录入",
            "较晚",
        ],
    )
    for timestamp in (
        "0.500",
        "0.750",
        "1.000",
        "1.500",
        "1.750",
        "3.000",
        "4.125",
    ):
        assert re.search(rf"(?<![\d.]){timestamp}(?!\d)", output)


def test_subtitle_search_cli_reports_no_matches_in_chinese_and_exits_successfully(
    tmp_path: Path, capsys
) -> None:
    source = tmp_path / "字幕.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")

    result = main(["subtitle-search", str(source), "不存在的关键词"])

    output = capsys.readouterr().out
    assert result == 0
    assert re.search(r"未找到|没有(?:找到|匹配)|未命中", output)
    assert "最早" not in output


def test_subtitle_search_cli_help_is_simplified_chinese(capsys) -> None:
    try:
        main(["subtitle-search", "--help"])
    except SystemExit as error:
        assert error.code == 0
    else:
        raise AssertionError("--help 应正常退出")

    help_text = capsys.readouterr().out
    assert "subtitle-search" in help_text
    assert "位置参数:" in help_text
    assert "选项:" in help_text
    assert "show this help message" not in help_text


def _assert_source_number_order(output: str, expected: list[int]) -> None:
    positions = []
    for number in expected:
        number_patterns = [
            re.compile(rf"(?m)^\s*{number}[.、:：)](?:\s+|(?=\[))"),
            re.compile(rf"(?:字幕(?:序号)?|序号)\s*[:：]?\s*{number}\b"),
            re.compile(rf"(?m)^\s*#\s*{number}\b"),
        ]
        found = [match.start() for pattern in number_patterns if (match := pattern.search(output))]
        assert found, f"输出缺少原字幕序号 {number}: {output!r}"
        positions.append(min(found))
    assert positions == sorted(positions), output


def _assert_text_order(output: str, expected: list[str]) -> None:
    positions = [output.find(text) for text in expected]
    assert all(position >= 0 for position in positions), output
    assert positions == sorted(positions), output
