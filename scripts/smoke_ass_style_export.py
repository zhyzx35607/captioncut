#!/usr/bin/env python3
"""用真实 CaptionCut CLI 验证 ASS 样式预设导出。"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FONT_SIZE_OVERRIDE = 37
POSITION_OVERRIDE = 14
SAFE_BOTTOM_POSITION = 88
SRT_CONTENT = (
    "1\n"
    "00:00:01,230 --> 00:00:02,670\n"
    "中文第一行\n第二行字幕\n\n"
    "2\n"
    "00:00:03,410 --> 00:00:04,990\n"
    "第二条字幕，检查顺序。\n"
)
VTT_CONTENT = (
    "WEBVTT\n\n"
    "00:00:01.230 --> 00:00:02.670\n"
    "中文第一行\n第二行字幕\n\n"
    "00:00:03.410 --> 00:00:04.990\n"
    "第二条字幕，检查顺序。\n"
)
EXPECTED_EVENTS = [
    ("0:00:01.23", "0:00:02.67", r"中文第一行\N第二行字幕"),
    ("0:00:03.41", "0:00:04.99", "第二条字幕，检查顺序。"),
]
REQUIRED_PRESETS = ("simple", "outline", "safe-bottom")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_environment() -> dict[str, str]:
    environment = os.environ.copy()
    source_path = str(PROJECT_ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (source_path, environment.get("PYTHONPATH")) if path
    )
    environment["PYTHONUTF8"] = "1"
    return environment


def run(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        cwd=PROJECT_ROOT,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def preset_choices(help_text: str) -> set[str]:
    match = re.search(r"--preset\s+\{([^}]+)\}", help_text, re.IGNORECASE)
    if match is None:
        return set()
    return {value.strip() for value in match.group(1).split(",") if value.strip()}


def parse_ass(path: Path) -> tuple[dict[str, str], list[dict[str, str]], dict[str, str]]:
    raw = path.read_bytes()
    require(raw, f"ASS 输出为空：{path}")
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise RuntimeError(f"ASS 文件不是有效 UTF-8：{path}") from error
    require("中文第一行" in content and "第二条字幕" in content, f"ASS 文件缺少中文：{path}")

    sections: dict[str, list[str]] = {}
    current_section = ""
    for line in content.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        section_match = re.fullmatch(r"\[(.+)]", line.strip())
        if section_match:
            current_section = section_match.group(1)
            sections.setdefault(current_section, [])
        elif current_section:
            sections[current_section].append(line)

    script_info = {
        key.strip(): value.strip()
        for line in sections.get("Script Info", [])
        if ":" in line
        for key, value in (line.split(":", 1),)
    }
    style_lines = sections.get("V4+ Styles", sections.get("V4 Styles", []))
    style_format = next(
        (line.partition(":")[2].strip() for line in style_lines if line.startswith("Format:")),
        "",
    )
    style_values = next(
        (line.partition(":")[2].strip() for line in style_lines if line.startswith("Style:")),
        "",
    )
    require(style_format and style_values, f"ASS 样式区缺少 Format/Style：{path}")
    style_keys = [key.strip() for key in style_format.split(",")]
    style_fields = [value.strip() for value in style_values.split(",")]
    require(len(style_keys) == len(style_fields), f"ASS 样式字段数量错误：{path}")
    style = dict(zip(style_keys, style_fields, strict=True))

    event_lines = sections.get("Events", [])
    event_format = next(
        (line.partition(":")[2].strip() for line in event_lines if line.startswith("Format:")),
        "",
    )
    require(event_format, f"ASS 事件区缺少 Format：{path}")
    event_keys = [key.strip() for key in event_format.split(",")]
    dialogues: list[dict[str, str]] = []
    for line in event_lines:
        if not line.startswith("Dialogue:"):
            continue
        values = [value.strip() for value in line.partition(":")[2].split(",", len(event_keys) - 1)]
        require(len(values) == len(event_keys), f"ASS Dialogue 字段数量错误：{line}")
        dialogues.append(dict(zip(event_keys, values, strict=True)))
    return style, dialogues, script_info


def event_text(value: str) -> str:
    text = re.sub(r"\{[^}]*}", "", value)
    return text.replace(r"\n", r"\N").replace(r"\h", " ")


def validate_events(
    dialogues: list[dict[str, str]], path: Path, expected: list[tuple[str, str, str]] = EXPECTED_EVENTS
) -> None:
    actual = [
        (event.get("Start", ""), event.get("End", ""), event_text(event.get("Text", "")))
        for event in dialogues
    ]
    require(len(actual) == len(expected), f"预期 {len(expected)} 条 ASS Dialogue，实际 {len(actual)} 条：{actual!r}；文件：{path}")
    require(actual == expected, f"ASS 文本、顺序或厘秒时间不符：{actual!r}；文件：{path}")


def event_position(dialogue: dict[str, str], path: Path) -> tuple[int, int]:
    match = re.search(r"\\pos\(\s*(\d+)\s*,\s*(\d+)\s*\)", dialogue.get("Text", ""))
    require(match is not None, f"ASS Dialogue 缺少显式 \\pos 坐标：{path}")
    return int(match.group(1)), int(match.group(2))


def style_signature(style: dict[str, str], dialogues: list[dict[str, str]]) -> tuple[object, ...]:
    return tuple(sorted(style.items())) + tuple(
        event_position(dialogue, Path("ASS Dialogue")) for dialogue in dialogues
    )


def main() -> int:
    environment = make_environment()
    cli = [sys.executable, "-m", "captioncut"]
    help_result = run([*cli, "export-ass", "--help"], environment)
    help_text = help_result.stdout + help_result.stderr
    for option in ("--output", "--preset", "--font-size", "--position"):
        require(option in help_text, f"captioncut export-ass 尚未提供 {option}。")
    choices = preset_choices(help_text)
    missing_presets = set(REQUIRED_PRESETS) - choices
    require(
        not missing_presets,
        f"export-ass 缺少预期样式预设：{', '.join(sorted(missing_presets))}；当前选项：{', '.join(sorted(choices))}",
    )

    with tempfile.TemporaryDirectory(prefix="captioncut-ass-style-export-") as temporary:
        work_dir = Path(temporary)
        source = work_dir / "source.srt"
        source.write_text(SRT_CONTENT, encoding="utf-8")
        summaries: list[str] = []
        signatures: dict[str, tuple[object, ...]] = {}

        for preset in REQUIRED_PRESETS:
            output = work_dir / f"{preset}.ass"
            command = [
                *cli,
                "export-ass",
                str(source),
                "--output",
                str(output),
                "--preset",
                preset,
                "--font-size",
                str(FONT_SIZE_OVERRIDE),
            ]
            if preset != "safe-bottom":
                command.extend(("--position", str(POSITION_OVERRIDE)))
            run(command, environment)
            require(output.is_file(), f"CLI 未生成 ASS 文件：{output}")
            style, dialogues, script_info = parse_ass(output)
            validate_events(dialogues, output)
            require(
                style.get("Fontsize") == str(FONT_SIZE_OVERRIDE),
                f"字号覆盖 {FONT_SIZE_OVERRIDE} 未写入 ASS：{style!r}；文件：{output}",
            )
            require("PlayResY" in script_info, f"ASS Script Info 缺少 PlayResY：{output}")
            try:
                play_res_y = int(script_info["PlayResY"])
            except ValueError as error:
                raise RuntimeError(f"ASS PlayResY 无效：{script_info['PlayResY']!r}；文件：{output}") from error

            x, y = event_position(dialogues[0], output)
            if preset == "safe-bottom":
                expected_y = round(play_res_y * SAFE_BOTTOM_POSITION / 100)
                require(
                    y == expected_y,
                    f"safe-bottom 位置错误：预期 y={expected_y}（{SAFE_BOTTOM_POSITION}%），实际 y={y}；文件：{output}",
                )
            else:
                expected_y = round(play_res_y * POSITION_OVERRIDE / 100)
                require(
                    y == expected_y,
                    f"位置覆盖未生效：预期 y={expected_y}（{POSITION_OVERRIDE}%），实际 y={y}；文件：{output}",
                )

            signatures[preset] = style_signature(style, dialogues)
            summaries.append(
                f"{output.name}: preset={preset}, events={len(dialogues)}, "
                f"font={style['Fontsize']}, position=({x},{y}), bytes={output.stat().st_size}"
            )

        require(
            len(set(signatures.values())) == len(REQUIRED_PRESETS),
            f"三个预设没有产生可区分的 ASS 样式或位置：{signatures!r}",
        )

        vtt_source = work_dir / "source.vtt"
        vtt_source.write_text(VTT_CONTENT, encoding="utf-8")
        vtt_output = work_dir / "vtt.ass"
        run(
            [
                *cli,
                "export-ass",
                str(vtt_source),
                "--output",
                str(vtt_output),
                "--preset",
                "outline",
                "--font-size",
                str(FONT_SIZE_OVERRIDE),
                "--position",
                str(POSITION_OVERRIDE),
            ],
            environment,
        )
        vtt_style, vtt_dialogues, _ = parse_ass(vtt_output)
        validate_events(vtt_dialogues, vtt_output)
        require(
            vtt_style.get("Fontsize") == str(FONT_SIZE_OVERRIDE),
            f"VTT 导出的字号覆盖错误：{vtt_style!r}；文件：{vtt_output}",
        )
        summaries.append(
            f"{vtt_output.name}: source=VTT, events={len(vtt_dialogues)}, font={vtt_style['Fontsize']}"
        )
        for summary in summaries:
            print(summary)

    print("ASS 样式导出 CLI 冒烟通过：SRT/VTT、预设、中文文本、时间轴和覆盖项均校验成功。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"ASS 样式导出冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
