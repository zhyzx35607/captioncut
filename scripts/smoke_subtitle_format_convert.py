#!/usr/bin/env python3
"""用 CaptionCut CLI 验证 SRT 与 WebVTT 的双向转换。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_SRT_TIMESTAMP = re.compile(r"^(\d+):(\d{2}):(\d{2}),(\d{3})$")
_VTT_TIMESTAMP = re.compile(r"^(?:(\d+):)?(\d{2}):(\d{2})\.(\d{3})$")
_TIMING_LINE = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:\s+.*)?$")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def cli_command() -> list[str]:
    installed_cli = shutil.which("captioncut")
    if installed_cli:
        return [installed_cli]
    return [sys.executable, "-m", "captioncut"]


def run(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def timestamp_milliseconds(value: str, subtitle_format: str) -> int:
    pattern = _SRT_TIMESTAMP if subtitle_format == "srt" else _VTT_TIMESTAMP
    match = pattern.fullmatch(value)
    require(match is not None, f"{subtitle_format.upper()} 时间码无效：{value}")
    hours_text, minutes_text, seconds_text, milliseconds_text = match.groups()
    hours = int(hours_text or 0)
    minutes = int(minutes_text)
    seconds = int(seconds_text)
    require(minutes < 60 and seconds < 60, f"时间码超出范围：{value}")
    return (((hours * 60 + minutes) * 60 + seconds) * 1000) + int(milliseconds_text)


def read_cues(path: Path) -> list[tuple[int, int, str]]:
    subtitle_format = path.suffix.lower().lstrip(".")
    require(subtitle_format in {"srt", "vtt"}, f"不支持的测试字幕格式：{path.suffix}")
    content = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n[ \t]*\n+", content.strip())
    if subtitle_format == "vtt":
        require(bool(blocks) and blocks[0].startswith("WEBVTT"), f"VTT 缺少 WEBVTT 标头：{path}")
        blocks = blocks[1:]
    else:
        require(not content.startswith("WEBVTT"), f"SRT 不应包含 WebVTT 标头：{path}")

    cues: list[tuple[int, int, str]] = []
    for block in blocks:
        lines = block.splitlines()
        timing_index = next(
            (index for index, line in enumerate(lines) if _TIMING_LINE.fullmatch(line)),
            None,
        )
        require(timing_index is not None, f"字幕条目缺少时间范围：{block!r}")
        if subtitle_format == "srt":
            require(
                timing_index == 1 and lines[0].strip().isdigit(),
                f"SRT 字幕条目缺少序号：{block!r}",
            )
        timing = _TIMING_LINE.fullmatch(lines[timing_index])
        require(timing is not None, f"字幕时间范围无效：{lines[timing_index]}")
        start = timestamp_milliseconds(timing.group(1), subtitle_format)
        end = timestamp_milliseconds(timing.group(2), subtitle_format)
        text = "\n".join(lines[timing_index + 1 :])
        cues.append((start, end, text))
    return cues


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-format-convert-") as temporary:
        work_dir = Path(temporary)
        home_dir = work_dir / "home"
        home_dir.mkdir()
        environment = os.environ.copy()
        environment["HOME"] = str(home_dir)
        environment["XDG_CONFIG_HOME"] = str(home_dir / ".config")
        environment["PYTHONUTF8"] = "1"
        if shutil.which("captioncut") is None:
            source_path = str(PROJECT_ROOT / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                path for path in (source_path, environment.get("PYTHONPATH")) if path
            )

        edge_case_srt = work_dir / "edge-cases.srt"
        edge_case_srt.write_text(
            "1\n"
            "00:00:01,237 --> 00:00:02,684\n"
            "你好，字幕格式转换！\n\n"
            "2\n"
            "00:01:02,009 --> 00:01:04,876\n"
            "第二条字幕\n包含两行文本\n\n"
            "3\n"
            "01:02:03,456 --> 01:02:05,789\n"
            "跨小时的时间码也要保留毫秒。\n",
            encoding="utf-8",
        )
        source_paths = (PROJECT_ROOT / "examples" / "sample.srt", edge_case_srt)
        command = cli_command()
        for source_srt in source_paths:
            converted_vtt = work_dir / f"{source_srt.stem}.vtt"
            round_trip_srt = work_dir / f"{source_srt.stem}-round-trip.srt"
            expected_cues = read_cues(source_srt)

            run(
                [*command, "subtitle-convert", str(source_srt), "-o", str(converted_vtt)],
                environment,
            )
            converted_cues = read_cues(converted_vtt)
            require(
                converted_cues == expected_cues,
                f"SRT 转 VTT 后字幕文本或毫秒时间轴发生变化：\n"
                f"输入：{expected_cues!r}\n输出：{converted_cues!r}",
            )

            run(
                [*command, "subtitle-convert", str(converted_vtt), "-o", str(round_trip_srt)],
                environment,
            )
            round_trip_cues = read_cues(round_trip_srt)
            require(
                round_trip_cues == expected_cues,
                f"VTT 转 SRT 后字幕文本或毫秒时间轴发生变化：\n"
                f"输入：{expected_cues!r}\n输出：{round_trip_cues!r}",
            )

    print("字幕格式转换 CLI 冒烟通过：仓库 SRT 样例与中文、多行、跨小时字幕均可往返转换。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"字幕格式转换冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
