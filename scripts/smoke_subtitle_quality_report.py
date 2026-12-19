#!/usr/bin/env python3
"""Exercise subtitle-quality diagnostics through the real CaptionCut CLI."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"


def main() -> int:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path
        for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH"))
        if path
    )
    subtitle = (
        "1\n00:00:01,000 --> 00:00:03,000\n正常字幕\n\n"
        "2\n00:00:00,750 --> 00:00:01,250\n"
        "这是一条需要很快阅读的字幕内容\n\n"
        "3\n00:00:08,000 --> 00:00:09,000\n结束\n"
    )

    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-quality-") as temporary:
        subtitle_path = Path(temporary) / "quality-check.srt"
        report_path = Path(temporary) / "quality-report.md"
        source_bytes = subtitle.encode("utf-8")
        subtitle_path.write_bytes(source_bytes)
        source_hash = hashlib.sha256(source_bytes).hexdigest()

        command = [
            sys.executable,
            "-m",
            "captioncut.cli",
            "lint",
            str(subtitle_path),
            "--quality",
            "--format",
            "markdown",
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
            raise RuntimeError("The CLI did not export the quality report.")
        report = report_path.read_text(encoding="utf-8")
        if "# 字幕质量检查报告" not in report or "| 字幕序号 |" not in report:
            raise RuntimeError(f"The exported report is not a readable issue list:\n{report}")

        issue_rows = [
            line
            for line in report.splitlines()
            if line.startswith("|") and "---" not in line
        ]
        if "- 问题数量：4" not in report.splitlines():
            raise RuntimeError(f"The exported report has an unexpected issue count:\n{report}")

        expected_issue_rows = (
            "| 2 | 1 | 0.750–1.250 秒 | 1.000–3.000 秒 | 0.750–1.250 秒 | 字幕时间顺序倒退 |",
            "| 1 | 2 | 1.000–3.000 秒 | 0.750–1.250 秒 | 1.000–1.250 秒 | 字幕重叠 |",
            "| 3 | 1 | 8.000–9.000 秒 | 1.000–3.000 秒 | 3.000–8.000 秒 | 字幕空档 |",
            "| 2 | — | 0.750–1.250 秒 | — | 0.750–1.250 秒 | 阅读速度 |",
        )
        for expected_row in expected_issue_rows:
            if not any(expected_row in row for row in issue_rows):
                raise RuntimeError(
                    f"Expected report detail not found: {expected_row}\n"
                    f"Report:\n{report}"
                )

        if subtitle_path.read_bytes() != source_bytes:
            raise RuntimeError("The subtitle-quality command modified its source file.")
        if hashlib.sha256(subtitle_path.read_bytes()).hexdigest() != source_hash:
            raise RuntimeError("The subtitle source SHA-256 changed during inspection.")

    print(
        "字幕质量报告冒烟通过：已定位顺序异常、重叠、长空档和过快阅读，"
        "并确认源字幕字节与 SHA-256 未改变。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
