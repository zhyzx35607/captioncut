#!/usr/bin/env python3
"""通过正式 CLI 冒烟验证多份 SRT 的偏移合并及预览。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"

PART_ONE = (
    "7\n00:00:00,250 --> 00:00:00,750\n第一部分 A\n\n"
    "19\n00:00:01,000 --> 00:00:01,500\n第一部分 B\n"
)
PART_TWO = (
    "42\n00:00:00,500 --> 00:00:01,000\n第二部分 A\n\n"
    "58\n00:00:02,000 --> 00:00:02,250\n第二部分 B\n"
)
EXPECTED_SRT = (
    "1\n00:00:00,250 --> 00:00:00,750\n第一部分 A\n\n"
    "2\n00:00:01,000 --> 00:00:01,500\n第一部分 B\n\n"
    "3\n00:00:02,000 --> 00:00:02,500\n第二部分 A\n\n"
    "4\n00:00:03,500 --> 00:00:03,750\n第二部分 B"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="captioncut-merge-srt-") as temporary:
        work_dir = Path(temporary)
        first = work_dir / "part-one.srt"
        second = work_dir / "part-two.srt"
        output = work_dir / "merged.srt"
        first.write_text(PART_ONE, encoding="utf-8")
        second.write_text(PART_TWO, encoding="utf-8")

        environment = os.environ.copy()
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
        )
        command = [
            sys.executable,
            "-m",
            "captioncut",
            "merge-srt",
            str(first),
            str(second),
            "--offsets",
            "0,1.5",
            "--output",
            str(output),
            "--preview",
        ]
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        require(
            result.returncode == 0,
            f"合并命令失败（退出码 {result.returncode}）：\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        require(output.is_file(), "合并命令未生成输出 SRT。")
        actual_srt = output.read_text(encoding="utf-8").strip()
        require(
            actual_srt == EXPECTED_SRT,
            f"合并 SRT 的顺序、偏移时间轴或连续编号错误：\n{actual_srt}",
        )
        require(result.stdout.strip(), "--preview 未在 stdout 输出预览。")
        for preview_text in (
            "00:00:00,250 --> 00:00:00,750",
            "00:00:01,000 --> 00:00:01,500",
            "00:00:02,000 --> 00:00:02,500",
            "00:00:03,500 --> 00:00:03,750",
            "第一部分 A",
            "第一部分 B",
            "第二部分 A",
            "第二部分 B",
        ):
            require(
                preview_text in result.stdout,
                f"stdout 预览缺少字幕时间或正文：{preview_text}",
            )

    print("CaptionCut SRT 合并 CLI 实跑通过：偏移、顺序、时间轴、连续编号和预览正确。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        print(f"CaptionCut SRT 合并实跑失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
