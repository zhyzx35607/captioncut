#!/usr/bin/env python3
"""用 CaptionCut CLI 验证 SRT 与 WebVTT 的批量转换。"""

from __future__ import annotations

import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"

sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import SubtitleCue, read_srt, read_vtt  # noqa: E402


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


def run_cli(
    inputs: list[Path], target_format: str, output_dir: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "subtitle-convert-batch",
            *(str(path) for path in inputs),
            "--format",
            target_format,
            "--output-dir",
            str(output_dir),
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def assert_cues_equal(
    actual: list[SubtitleCue], expected: list[SubtitleCue], *, label: str
) -> None:
    require(
        len(actual) == len(expected),
        f"{label}: expected {len(expected)} cues, got {len(actual)}",
    )
    for index, (actual_cue, expected_cue) in enumerate(
        zip(actual, expected, strict=True), 1
    ):
        require(
            math.isclose(actual_cue.start, expected_cue.start, abs_tol=0.0005)
            and math.isclose(actual_cue.end, expected_cue.end, abs_tol=0.0005)
            and actual_cue.text == expected_cue.text,
            f"{label}: cue {index} changed: expected {expected_cue}, got {actual_cue}",
        )


def check_successful_conversion(
    inputs: list[tuple[Path, list[SubtitleCue]]],
    target_format: str,
    output_dir: Path,
    environment: dict[str, str],
) -> None:
    result = run_cli([path for path, _ in inputs], target_format, output_dir, environment)
    require(
        result.returncode == 0,
        f"批量转换失败（退出码 {result.returncode}）：\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    )

    for source, expected_cues in inputs:
        output = output_dir / f"{source.stem}.{target_format}"
        require(output.is_file(), f"未生成预期的输出字幕文件：{output}")
        content = output.read_text(encoding="utf-8-sig")
        if target_format == "vtt":
            require(content.startswith("WEBVTT\n"), f"输出不是有效的 WebVTT 文件：{output}")
            actual_cues = read_vtt(output)
        else:
            require(
                not content.startswith("WEBVTT"),
                f"SRT 输出包含 WebVTT 标头：{output}",
            )
            actual_cues = read_srt(output)
        assert_cues_equal(actual_cues, expected_cues, label=str(output))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="captioncut-batch-subtitle-convert-") as temporary:
        work_dir = Path(temporary)
        home_dir = work_dir / "home"
        home_dir.mkdir()
        environment = make_environment(home_dir)

        srt_inputs = [
            (
                work_dir / "srt-source" / "first.srt",
                [
                    SubtitleCue(1.237, 2.684, "你好，第一份字幕！"),
                    SubtitleCue(62.009, 64.876, "多行第一行\n多行第二行"),
                ],
                "1\n00:00:01,237 --> 00:00:02,684\n你好，第一份字幕！\n\n"
                "2\n00:01:02,009 --> 00:01:04,876\n多行第一行\n多行第二行\n",
            ),
            (
                work_dir / "srt-source" / "second.srt",
                [SubtitleCue(3723.456, 3725.789, "跨小时字幕时间也要保留。")],
                "1\n01:02:03,456 --> 01:02:05,789\n跨小时字幕时间也要保留。\n",
            ),
        ]
        vtt_inputs = [
            (
                work_dir / "vtt-source" / "third.vtt",
                [
                    SubtitleCue(4.111, 5.999, "WebVTT 第一份字幕。"),
                    SubtitleCue(63.456, 64.789, "第二条 WebVTT 字幕。"),
                ],
                "WEBVTT\n\ncue-1\n00:00:04.111 --> 00:00:05.999\nWebVTT 第一份字幕。\n\n"
                "00:01:03.456 --> 00:01:04.789\n第二条 WebVTT 字幕。\n",
            ),
            (
                work_dir / "vtt-source" / "fourth.vtt",
                [SubtitleCue(3723.456, 3725.789, "跨小时 WebVTT 字幕。")],
                "WEBVTT\n\n01:02:03.456 --> 01:02:05.789\n跨小时 WebVTT 字幕。\n",
            ),
        ]

        for source, _, content in [*srt_inputs, *vtt_inputs]:
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(content, encoding="utf-8")

        check_successful_conversion(
            [(source, cues) for source, cues, _ in srt_inputs],
            "vtt",
            work_dir / "srt-to-vtt",
            environment,
        )
        check_successful_conversion(
            [(source, cues) for source, cues, _ in vtt_inputs],
            "srt",
            work_dir / "vtt-to-srt",
            environment,
        )

        invalid_source = work_dir / "srt-source" / "invalid.srt"
        invalid_source.write_text("1\n不是有效时间范围\n字幕内容\n", encoding="utf-8")
        invalid_result = run_cli(
            [invalid_source], "vtt", work_dir / "invalid-output", environment
        )
        error_output = f"{invalid_result.stdout}\n{invalid_result.stderr}"
        require(
            invalid_result.returncode != 0,
            "无效输入意外地通过了批量字幕转换",
        )
        require(
            "输入字幕文件" in error_output
            and str(invalid_source) in error_output
            and "无效" in error_output,
            f"错误信息未用中文指出无效输入文件：\n{error_output}",
        )

    print("批量字幕转换 CLI 冒烟通过：SRT/VTT 双向输出保留文本与毫秒时间轴，且错误指出无效文件。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"批量字幕转换冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
