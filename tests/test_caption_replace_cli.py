from __future__ import annotations

import os
from pathlib import Path

from captioncut.cli import main
from captioncut.subtitles import parse_srt

SOURCE_TEXT = (
    "1\n00:00:00,000 --> 00:00:01,000\n剪影和剪影\n\n"
    "2\n00:00:01,000 --> 00:00:02,000\n不变\n\n"
    "3\n00:00:02,000 --> 00:00:03,000\n剪影\n"
)


def test_replace_cli_help_is_simplified_chinese(capsys) -> None:
    try:
        main(["replace", "--help"])
    except SystemExit as error:
        assert error.code == 0
    else:
        raise AssertionError("--help 应正常退出")

    help_text = capsys.readouterr().out
    assert "位置参数:" in help_text
    assert "选项:" in help_text
    assert "显示此帮助信息并退出" in help_text
    assert "区分大小写并逐字匹配" in help_text
    assert "按输入 SRT 字幕序号从 1 开始" in help_text
    assert "show this help message" not in help_text


def test_replace_cli_previews_matches_without_writing_output(
    tmp_path: Path, capsys
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")

    result = main(["replace", str(source), "--find", "剪影", "--replace", "剪映"])

    assert result == 0
    assert source.read_text(encoding="utf-8") == SOURCE_TEXT
    assert "共命中 2 条字幕，匹配文本共 3 处。" in capsys.readouterr().out
    assert not (tmp_path / "captions.fixed.srt").exists()


def test_replace_cli_exports_only_selected_matches_and_preserves_source(
    tmp_path: Path, capsys
) -> None:
    source = tmp_path / "captions.srt"
    output = tmp_path / "corrected.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")

    result = main(
        [
            "replace",
            str(source),
            "--find",
            "剪影",
            "--replace",
            "剪映",
            "--select",
            "3",
            "-o",
            str(output),
            "--yes",
        ]
    )

    assert result == 0
    assert source.read_text(encoding="utf-8") == SOURCE_TEXT
    assert [cue.text for cue in parse_srt(output.read_text(encoding="utf-8"))] == [
        "剪影和剪影",
        "不变",
        "剪映",
    ]
    assert "已替换 1 条字幕" in capsys.readouterr().out


def test_replace_cli_rejects_hard_link_to_source_as_output(
    tmp_path: Path, capsys
) -> None:
    source = tmp_path / "captions.srt"
    output = tmp_path / "alias.srt"
    source.write_text(SOURCE_TEXT, encoding="utf-8")
    try:
        os.link(source, output)
    except OSError as error:
        raise AssertionError(f"hard links unavailable in test directory: {error}") from error

    result = main(
        [
            "replace",
            str(source),
            "--find",
            "剪影",
            "--replace",
            "剪映",
            "-o",
            str(output),
            "--yes",
        ]
    )

    assert result == 1
    assert "不能覆盖导入的原字幕文件" in capsys.readouterr().err
    assert source.read_text(encoding="utf-8") == SOURCE_TEXT
    assert output.read_text(encoding="utf-8") == SOURCE_TEXT
