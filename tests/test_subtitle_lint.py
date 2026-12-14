from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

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
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )


def test_lint_srt_reports_timing_line_for_each_issue_and_renders_markdown(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(
        "1\n00:00:01,000 --> 00:00:04,000\n正常字幕\n\n"
        "2\n00:00:03,000 --> 00:00:05,000\n重叠字幕\n\n"
        "3\n00:00:06,000 --> 00:00:05,000\n反向时间\n\n"
        "4\n00:00:07,000 --> 00:00:08,000\n\n"
        "5\n00:00:09,000 --> 00:00:10,000\n这是一条非常非常长的字幕\n",
        encoding="utf-8",
    )

    result = _lint(source, "--format", "json", "--max-chars", "8")
    report = json.loads(result.stdout)
    assert result.stderr == ""
    assert report.keys() == {"source", "format", "max_chars", "issue_count", "issues"}
    assert report["source"] == str(source)
    assert report["format"] == "srt"
    assert report["max_chars"] == 8
    assert report["issue_count"] == 4
    assert all(
        issue.keys()
        == {"subtitle_index", "line_number", "time_range", "text", "issue_type", "message", "suggestion"}
        for issue in report["issues"]
    )
    issues = {issue["issue_type"]: issue for issue in report["issues"]}
    assert set(issues) == {"overlap", "inverted_timing", "empty_text", "overlong_text"}
    assert {
        issue_type: issue["line_number"] for issue_type, issue in issues.items()
    } == {"overlap": 6, "inverted_timing": 10, "empty_text": 14, "overlong_text": 17}
    assert issues["overlap"]["subtitle_index"] == 2

    markdown = _lint(source, "--format", "markdown", "--max-chars", "8").stdout
    assert markdown.startswith("# 字幕检查报告\n")
    assert "| 字幕序号 | 源码行号 | 时间范围 | 字幕文本 | 问题类型 |" in markdown
    assert "| 2 | 6 | 00:00:03,000 --> 00:00:05,000 | 重叠字幕 | overlap |" in markdown
    assert "| 3 | 10 | 00:00:06,000 --> 00:00:05,000 | 反向时间 | inverted_timing |" in markdown
    assert "| 4 | 14 | 00:00:07,000 --> 00:00:08,000 |  | empty_text |" in markdown
    assert "| 5 | 17 | 00:00:09,000 --> 00:00:10,000 | 这是一条非常非常长的字幕 | overlong_text |" in markdown


def test_lint_vtt_parses_standard_header_and_reports_overlap_line(tmp_path: Path) -> None:
    source = tmp_path / "captions.vtt"
    source.write_text(
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:01.500\nFirst cue\n\n"
        "00:00:01.000 --> 00:00:02.000\nSecond cue\n",
        encoding="utf-8",
    )

    report = json.loads(_lint(source, "--format", "json").stdout)
    assert report["format"] == "vtt"
    assert report["issue_count"] == 1
    assert report["issues"] == [
        {
            "subtitle_index": 2,
            "line_number": 6,
            "time_range": "00:00:01.000 --> 00:00:02.000",
            "text": "Second cue",
            "issue_type": "overlap",
            "message": "第 2 条字幕与第 1 条字幕时间重叠。",
            "suggestion": "调整字幕时间范围，避免与其他字幕同时显示。",
        }
    ]
