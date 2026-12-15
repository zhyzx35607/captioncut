"""SRT 和 WebVTT 字幕文件转换。"""

from __future__ import annotations

from pathlib import Path

from .srt import read_srt, write_srt
from .vtt import read_vtt, write_vtt


def _format_for_path(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".srt":
        return "srt"
    if suffix == ".vtt":
        return "vtt"
    raise ValueError("字幕格式转换仅支持 .srt 和 .vtt 文件。")


def convert_subtitle_file(source: str | Path, target: str | Path) -> Path:
    """按文件扩展名在 SRT 与 WebVTT 之间转换并返回目标路径。"""

    source_path = Path(source)
    target_path = Path(target)
    source_format = _format_for_path(source)
    target_format = _format_for_path(target)
    if source_format == target_format:
        raise ValueError("输入和输出必须使用不同的字幕格式（.srt 与 .vtt）。")
    if source_path.resolve() == target_path.resolve():
        raise ValueError("输出字幕文件不能覆盖输入文件。")

    cues = read_srt(source_path) if source_format == "srt" else read_vtt(source_path)
    if target_format == "srt":
        return write_srt(cues, target_path)
    return write_vtt(cues, target_path)
