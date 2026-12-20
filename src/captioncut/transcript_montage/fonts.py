"""为精选字幕烧录选择并检查实际覆盖字幕文字的字体。"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ..subtitles import SubtitleCue


@dataclass(frozen=True, slots=True)
class SubtitleFont:
    path: Path
    family: str


def _coverage(charset: str, required: set[int]) -> set[int]:
    covered: set[int] = set()
    for interval in charset.split():
        first, separator, last = interval.partition("-")
        try:
            start = int(first, 16)
            end = int(last, 16) if separator else start
        except ValueError:
            continue
        covered.update(codepoint for codepoint in required if start <= codepoint <= end)
    return covered


def resolve_subtitle_font(
    cues: Iterable[SubtitleCue],
    family: str,
    font_path: str | os.PathLike[str] | None = None,
) -> SubtitleFont:
    """检查一个实际字体的字符集，避免缺字时静默导出方框字幕。"""

    required = {
        ord(character)
        for cue in cues
        for character in cue.text
        if not character.isspace() and ord(character) >= 32
    }
    if font_path is not None and not isinstance(font_path, (str, os.PathLike)):
        raise ValueError("字体文件路径必须是文本。")
    requested = str(font_path).strip() if font_path is not None else ""
    if requested:
        source = Path(requested).expanduser().resolve()
        if not source.is_file():
            raise ValueError("字体文件不存在，请填写本机可读取的中文字体文件路径（.ttf、.otf 或 .ttc）。")
        binary = shutil.which("fc-query")
        arguments = ["--format", "%{family[0]}\t%{charset}\n", str(source)]
    else:
        source = None
        binary = shutil.which("fc-match")
        arguments = ["--sort", "--format", "%{file}\t%{family[0]}\t%{charset}\n", family]
    if binary is None:
        raise ValueError("无法检查字幕字体字形，请先安装 fontconfig 和 Noto Sans CJK 中文字体后重试。")
    result = subprocess.run(
        [binary, *arguments], check=False, capture_output=True, text=True
    )
    if result.returncode:
        raise ValueError("无法读取字体文件，请安装 Noto Sans CJK 中文字体，或选择有效的中文字体文件。")
    best_coverage: set[int] = set()
    for line in result.stdout.splitlines():
        fields = line.split("\t")
        if source is not None and len(fields) == 2:
            candidate, candidate_family, charset = source, fields[0], fields[1]
        elif source is None and len(fields) == 3:
            candidate, candidate_family, charset = Path(fields[0]), fields[1], fields[2]
        else:
            continue
        covered = _coverage(charset, required)
        if len(covered) > len(best_coverage):
            best_coverage = covered
        if required.issubset(covered) and candidate_family and candidate.is_file():
            return SubtitleFont(candidate.resolve(), candidate_family)
    missing = " ".join(chr(codepoint) for codepoint in sorted(required - best_coverage)[:12])
    detail = f"，缺少字形：{missing}" if missing else ""
    raise ValueError(
        f"找不到能完整显示所选字幕的字体{detail}。请安装 Noto Sans CJK / 思源黑体等中文字体，"
        "或在字体路径中指定覆盖这些文字的 .ttf、.otf、.ttc 文件。"
    )
