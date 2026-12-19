from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _lint(source: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    return subprocess.run(
        [sys.executable, "-m", "captioncut", "lint", str(source), *arguments],
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )


def test_timeline_json_reports_chinese_categories_lines_and_ranges(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    original = (
        "1\n00:00:00,000 --> 00:00:02,000\n第一条\n\n"
        "2\n00:00:01,000 --> 00:00:03,000\n第二条\n\n"
        "3\n00:00:00,500 --> 00:00:05,000\n第三条\n"
    )
    source.write_text(original, encoding="utf-8")
    output = tmp_path / "timeline.json"

    result = _lint(
        source,
        "--timeline",
        "--media-duration",
        "4",
        "--format",
        "json",
        "--output",
        str(output),
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["source"] == str(source)
    assert report["format"] == "srt"
    assert report["media_duration"] == 4
    assert report["issue_count"] == 5
    assert [
        (
            issue["line_number"],
            issue["subtitle_index"],
            issue["related_line_number"],
            issue["related_subtitle_index"],
            issue["time_range"],
            issue["issue_type"],
        )
        for issue in report["issues"]
    ] == [
        (10, 3, 6, 2, "0.500–5.000 秒", "字幕时间顺序倒退"),
        (6, 2, 2, 1, "1.000–2.000 秒", "字幕时间重叠"),
        (10, 3, 2, 1, "0.500–2.000 秒", "字幕时间重叠"),
        (10, 3, 6, 2, "1.000–3.000 秒", "字幕时间重叠"),
        (10, 3, None, None, "4.000–5.000 秒", "超出媒体时长"),
    ]
    assert source.read_text(encoding="utf-8") == original


def test_timeline_markdown_export_includes_rows_and_preserves_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.vtt"
    original = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\ncaption\n"
    source.write_text(original, encoding="utf-8")
    output = tmp_path / "timeline.md"

    result = _lint(
        source,
        "--timeline",
        "--media-duration",
        "2",
        "--format",
        "markdown",
        "--output",
        str(output),
    )

    assert result.returncode == 0, result.stderr
    markdown = output.read_text(encoding="utf-8")
    assert markdown.startswith("# 字幕时间线检查报告\n")
    assert "| 字幕行号 | 字幕序号 | 关联行号 | 关联字幕序号 | 时间范围 | 问题类型 | 问题说明 |" in markdown
    assert "| 3 | 1 | — | — | 2.000–3.000 秒 | 超出媒体时长 |" in markdown
    assert source.read_text(encoding="utf-8") == original


def test_timeline_report_cannot_overwrite_source(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    original = "1\n00:00:01,000 --> 00:00:02,000\ncaption\n"
    source.write_text(original, encoding="utf-8")

    result = _lint(
        source,
        "--timeline",
        "--format",
        "json",
        "--output",
        str(source),
    )

    assert result.returncode == 1
    assert "报告输出路径不能覆盖输入字幕文件" in result.stderr
    assert source.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("duration", ["-1", "nan", "inf", "bad"])
def test_timeline_rejects_invalid_media_duration(
    tmp_path: Path, duration: str
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text("1\n00:00:01,000 --> 00:00:02,000\ncaption\n", encoding="utf-8")

    result = _lint(source, "--timeline", "--media-duration", duration)

    assert result.returncode == 2
    assert "视频时长必须是大于或等于 0 的有限数值" in result.stderr


def test_media_duration_requires_timeline_mode(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    source.write_text("1\n00:00:01,000 --> 00:00:02,000\ncaption\n", encoding="utf-8")

    result = _lint(source, "--media-duration", "4")

    assert result.returncode == 1
    assert "--media-duration 必须与 --timeline 一起使用" in result.stderr


@pytest.mark.parametrize("report_format", ["json", "markdown"])
def test_quality_report_exports_order_anomalies_with_cue_indexes_and_ranges(
    tmp_path: Path, report_format: str
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(
        "1\n00:00:02,000 --> 00:00:04,000\nfirst\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\nsecond\n\n"
        "3\n00:00:08,000 --> 00:00:09,000\nthird\n",
        encoding="utf-8",
    )
    original = source.read_text(encoding="utf-8")
    output = tmp_path / f"quality.{report_format}"

    result = _lint(
        source,
        "--quality",
        "--format",
        report_format,
        "--output",
        str(output),
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert source.read_text(encoding="utf-8") == original
    exported = output.read_text(encoding="utf-8")
    if report_format == "json":
        report = json.loads(exported)
        order_issue = next(
            issue for issue in report["issues"] if issue["issue_type"] == "字幕时间顺序倒退"
        )
        assert (
            order_issue["subtitle_index"],
            order_issue["related_subtitle_index"],
            order_issue["subtitle_time"],
            order_issue["related_subtitle_time"],
        ) == (2, 1, "1.000–2.000 秒", "2.000–4.000 秒")
        assert any(issue["issue_type"] == "字幕空档" for issue in report["issues"])
    else:
        assert exported.startswith("# 字幕质量检查报告\n")
        assert "| 字幕序号 | 关联字幕序号 | 字幕时间 | 关联字幕时间 | 检查时间 | 问题类型 |" in exported
        assert (
            "| 2 | 1 | 1.000–2.000 秒 | 2.000–4.000 秒 | "
            "1.000–2.000 秒 | 字幕时间顺序倒退 |"
        ) in exported
        assert "| 字幕空档 |" in exported

