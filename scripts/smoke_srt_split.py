#!/usr/bin/env python3
"""通过 CaptionCut CLI 冒烟验证 SRT 分割与内容保留。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"

sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import SubtitleCue, read_srt  # noqa: E402


SOURCE_SRT = (
    "1\n00:00:00,125 --> 00:00:00,900\n第一条字幕\n保留第二行\n\n"
    "2\n00:00:01,250 --> 00:00:01,875\n第二条字幕\n\n"
    "3\n00:00:03,010 --> 00:00:03,400\n第三条字幕，边界之前。\n\n"
    "4\n00:01:02,345 --> 00:01:03,000\n第四条字幕\n第四条的第二行\n\n"
    "5\n01:02:03,456 --> 01:02:04,789\n第五条字幕，最后一份。\n"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment(home_dir: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["HOME"] = str(home_dir)
    environment["XDG_CONFIG_HOME"] = str(home_dir / ".config")
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def cue_signature(cue: SubtitleCue) -> tuple[int, int, str]:
    return round(cue.start * 1000), round(cue.end * 1000), cue.text


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="captioncut-srt-split-") as temporary:
        work_dir = Path(temporary)
        home_dir = work_dir / "home"
        home_dir.mkdir()
        source = work_dir / "sample.srt"
        output_dir = work_dir / "split"
        source.write_text(SOURCE_SRT, encoding="utf-8")
        expected_cues = read_srt(source)
        require(len(expected_cues) == 5, "测试字幕应包含恰好 5 条字幕。")
        require(
            any("\n" in cue.text for cue in expected_cues),
            "测试字幕必须包含多行文字。",
        )
        require(
            len({cue_signature(cue)[:2] for cue in expected_cues}) == len(expected_cues),
            "测试字幕必须使用不同的时间码。",
        )

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "captioncut",
                "srt-split",
                str(source),
                "--per-file",
                "2",
                "--output-dir",
                str(output_dir),
            ],
            cwd=PROJECT_ROOT,
            env=make_environment(home_dir),
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        require(
            result.returncode == 0,
            f"SRT 分割命令失败（退出码 {result.returncode}）：\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )

        require(output_dir.is_dir(), f"未创建输出目录：{output_dir}")
        output_entries = list(output_dir.iterdir())
        output_files = sorted(
            (path for path in output_entries if path.is_file() and path.suffix.lower() == ".srt"),
            key=lambda path: path.name,
        )
        require(
            len(output_files) == 3 and len(output_entries) == 3,
            f"应恰好生成 3 个 SRT 文件，实际目录内容为："
            f"{[path.name for path in output_entries]}",
        )

        actual_groups = [read_srt(path) for path in output_files]
        actual_counts = [len(group) for group in actual_groups]
        require(
            actual_counts == [2, 2, 1],
            f"每份应分别包含 2、2、1 条字幕，实际为：{actual_counts}",
        )

        expected_groups = [expected_cues[:2], expected_cues[2:4], expected_cues[4:]]
        for index, (actual_group, expected_group) in enumerate(
            zip(actual_groups, expected_groups, strict=True), 1
        ):
            actual_signatures = [cue_signature(cue) for cue in actual_group]
            expected_signatures = [cue_signature(cue) for cue in expected_group]
            require(
                actual_signatures == expected_signatures,
                f"第 {index} 份字幕的顺序、边界、时间码或文字不匹配："
                f"期望 {expected_signatures}，实际 {actual_signatures}",
            )

        joined_cues = [cue for group in actual_groups for cue in group]
        require(
            [cue_signature(cue) for cue in joined_cues]
            == [cue_signature(cue) for cue in expected_cues],
            "按文件顺序拼回后与原字幕不同，可能有字幕遗漏、重复或错序。",
        )

    print("SRT 分割 CLI 冒烟通过：5 条字幕按 2/2/1 拆分，时间码、多行文字与顺序完整保留。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        print(f"SRT 分割冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
