#!/usr/bin/env python3
"""Exercise timeline diagnostics through the real CaptionCut CLI."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
MEDIA_DURATION = "10"
EXPECTED_ISSUE_TYPES = {"字幕时间顺序倒退", "字幕时间重叠", "超出媒体时长"}
EXPECTED_ISSUES = {
    "srt": [
        ("字幕时间顺序倒退", 10, 3, 6, 2, "2.000–6.000 秒"),
        ("字幕时间重叠", 6, 2, 2, 1, "3.000–4.000 秒"),
        ("字幕时间重叠", 10, 3, 2, 1, "2.000–4.000 秒"),
        ("字幕时间重叠", 10, 3, 6, 2, "3.000–5.000 秒"),
        ("超出媒体时长", 14, 4, None, None, "10.000–11.000 秒"),
    ],
    "vtt": [
        ("字幕时间顺序倒退", 9, 3, 6, 2, "2.000–6.000 秒"),
        ("字幕时间重叠", 6, 2, 3, 1, "3.000–4.000 秒"),
        ("字幕时间重叠", 9, 3, 3, 1, "2.000–4.000 秒"),
        ("字幕时间重叠", 9, 3, 6, 2, "3.000–5.000 秒"),
        ("超出媒体时长", 12, 4, None, None, "10.000–11.000 秒"),
    ],
}


def _run_timeline_lint(source: Path, report_path: Path) -> dict[str, Any]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path
        for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH"))
        if path
    )
    command = [
        sys.executable,
        "-m",
        "captioncut.cli",
        "lint",
        str(source),
        "--timeline",
        "--media-duration",
        MEDIA_DURATION,
        "--format",
        "json",
        "--output",
        str(report_path),
    ]
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    if not report_path.is_file():
        raise RuntimeError(f"The CLI did not create the JSON report: {report_path}")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"The CLI report is not valid UTF-8 JSON: {error}") from error
    if not isinstance(report, dict):
        raise RuntimeError("The timeline report must be a JSON object.")
    return report


def _validate_report(report: dict[str, Any], subtitle_format: str) -> None:
    if report.get("format") != subtitle_format:
        raise RuntimeError(
            f"Expected a {subtitle_format.upper()} report, got {report.get('format')!r}."
        )

    issues = report.get("issues")
    if not isinstance(issues, list) or report.get("issue_count") != len(issues):
        raise RuntimeError(f"{subtitle_format.upper()} report has an invalid issue list.")

    actual_issues = [
        (
            issue.get("issue_type"),
            issue.get("line_number"),
            issue.get("subtitle_index"),
            issue.get("related_line_number"),
            issue.get("related_subtitle_index"),
            issue.get("time_range"),
        )
        for issue in issues
        if isinstance(issue, dict)
    ]
    expected_issues = EXPECTED_ISSUES[subtitle_format]
    if actual_issues != expected_issues:
        raise RuntimeError(
            f"{subtitle_format.upper()} report issues differ from expected values: "
            f"{actual_issues!r}."
        )

    found_types = {issue[0] for issue in actual_issues}
    if found_types != EXPECTED_ISSUE_TYPES:
        raise RuntimeError(
            f"{subtitle_format.upper()} report has unexpected issue categories: "
            f"{sorted(found_types)}."
        )


def _verify_source_unchanged(source: Path, expected_bytes: bytes, expected_hash: str) -> None:
    actual_bytes = source.read_bytes()
    if actual_bytes != expected_bytes:
        raise RuntimeError(f"The timeline command modified its source subtitle: {source}")
    if hashlib.sha256(actual_bytes).hexdigest() != expected_hash:
        raise RuntimeError(f"The source subtitle SHA-256 changed during inspection: {source}")


def main() -> int:
    fixtures = {
        "srt": (
            "1\n00:00:01,000 --> 00:00:04,000\n第一条\n\n"
            "2\n00:00:03,000 --> 00:00:05,000\n第二条\n\n"
            "3\n00:00:02,000 --> 00:00:06,000\n第三条\n\n"
            "4\n00:00:09,000 --> 00:00:11,000\n超出媒体时长\n"
        ),
        "vtt": (
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:04.000\nFirst cue\n\n"
            "00:00:03.000 --> 00:00:05.000\nSecond cue\n\n"
            "00:00:02.000 --> 00:00:06.000\nThird cue\n\n"
            "00:00:09.000 --> 00:00:11.000\nBeyond media duration\n"
        ),
    }

    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-timeline-") as temporary:
        temporary_path = Path(temporary)
        for subtitle_format, content in fixtures.items():
            source = temporary_path / f"timeline.{subtitle_format}"
            report_path = temporary_path / f"timeline-{subtitle_format}.json"
            source_bytes = content.encode("utf-8")
            source.write_bytes(source_bytes)
            source_hash = hashlib.sha256(source_bytes).hexdigest()

            report = _run_timeline_lint(source, report_path)
            _validate_report(report, subtitle_format)
            _verify_source_unchanged(source, source_bytes, source_hash)

    print(
        "字幕时间线报告冒烟通过：SRT/VTT 均识别时间倒序、重叠和超出媒体时长，"
        "并确认源行号、字幕序号、时间范围及源文件字节保持不变。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"字幕时间线报告冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
