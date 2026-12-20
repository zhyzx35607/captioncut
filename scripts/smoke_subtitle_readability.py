#!/usr/bin/env python3
"""通过 CaptionCut CLI 冒烟验证 SRT 字幕可读性换行。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles.readability import split_long_srt_lines  # noqa: E402
from captioncut.subtitles.srt import parse_srt  # noqa: E402


MAX_CHARS = 12
SOURCE_SRT = (
    "1\n00:00:00,125 --> 00:00:02,900\n简短字幕原样保留\n\n"
    "2\n00:00:03,050 --> 00:00:05,900\n"
    "这是一条非常非常长的字幕需要合理换行且不能丢失任何字符。\n\n"
    "3\n00:00:08,010 --> 00:00:10,000\n"
    "多行字幕第一行\n第二行内容足够长需要按字符限制进行拆分。\n"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def timing_lines(content: str) -> list[str]:
    return [line for line in content.splitlines() if "-->" in line]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-readability-") as temporary:
        work_dir = Path(temporary)
        source = work_dir / "input.srt"
        output = work_dir / "output.srt"
        source.write_text(SOURCE_SRT, encoding="utf-8")

        expected_text, split_line_count = split_long_srt_lines(
            SOURCE_SRT, max_chars=MAX_CHARS
        )
        require(split_line_count == 2, f"应拆分 2 行字幕正文，实际为 {split_line_count} 行。")

        command = [
            sys.executable,
            "-m",
            "captioncut",
            "subtitle-wrap",
            str(source),
            "-o",
            str(output),
            "--max-chars",
            str(MAX_CHARS),
        ]
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=make_environment(),
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        require(
            result.returncode == 0,
            f"字幕换行命令失败（退出码 {result.returncode}）：\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        require(output.is_file(), "CLI 未生成输出 SRT 文件。")

        actual_text = output.read_text(encoding="utf-8")
        require(
            actual_text == expected_text,
            "CLI 输出与 split_long_srt_lines 模块 API 的结果不一致。",
        )
        require(
            timing_lines(actual_text) == timing_lines(SOURCE_SRT),
            "换行前后的字幕时间码不一致。",
        )

        original_cues = parse_srt(SOURCE_SRT)
        wrapped_cues = parse_srt(actual_text)
        require(len(original_cues) == 3, "测试输入应包含恰好 3 条字幕。")
        require(len(wrapped_cues) == len(original_cues), "字幕条目数量发生变化。")
        require(
            original_cues[0].text == wrapped_cues[0].text,
            "短字幕行未保持原样。",
        )

        for index, (original, wrapped) in enumerate(
            zip(original_cues, wrapped_cues, strict=True), start=1
        ):
            require(
                "".join(original.text.splitlines()) == "".join(wrapped.text.splitlines()),
                f"第 {index} 条字幕的原始文字字符未完整保留。",
            )

        for index in (1, 2):
            lines = wrapped_cues[index].text.splitlines()
            require(
                len(lines) > len(original_cues[index].text.splitlines()),
                f"第 {index + 1} 条字幕没有按字符限制换行。",
            )
            require(
                all(len(line) <= MAX_CHARS for line in lines),
                f"第 {index + 1} 条字幕存在超过 {MAX_CHARS} 字符的行：{lines}",
            )

        require(
            wrapped_cues[2].text.splitlines()[0]
            == original_cues[2].text.splitlines()[0],
            "多行字幕中原本较短的第一行未保持原样。",
        )

    print(
        "字幕可读性冒烟通过：短行保持原样，2 行过长字幕正文按 12 字符换行，"
        "时间码与全部原文字符均保留。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        print(f"字幕可读性冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
