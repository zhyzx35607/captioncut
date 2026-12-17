"""ASS 字幕样式导出。"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from pathlib import Path

from .srt import SubtitleCue

_PLAY_RES_X = 1920
_PLAY_RES_Y = 1080
_CENTISECONDS_PER_SECOND = 100

ASS_PRESETS: dict[str, dict[str, str | int | float]] = {
    "simple": {
        "font_name": "Arial",
        "font_size": 44,
        "primary_color": "&H00FFFFFF",
        "outline_color": "&H80000000",
        "back_color": "&H80000000",
        "bold": 0,
        "outline": 0,
        "shadow": 1,
        "position": "bottom",
    },
    "outline": {
        "font_name": "Arial",
        "font_size": 44,
        "primary_color": "&H00FFFFFF",
        "outline_color": "&H00000000",
        "back_color": "&H80000000",
        "bold": -1,
        "outline": 2.5,
        "shadow": 0,
        "position": "bottom",
    },
    "safe-bottom": {
        "font_name": "Arial",
        "font_size": 40,
        "primary_color": "&H00FFFFFF",
        "outline_color": "&H00000000",
        "back_color": "&H80000000",
        "bold": 0,
        "outline": 2,
        "shadow": 0,
        "position": 88,
    },
}

_NAMED_POSITIONS = {"bottom": 92, "center": 50, "top": 8}


def _time_from_centiseconds(value: int) -> str:
    hours, remainder = divmod(value, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    seconds, centiseconds = divmod(remainder, _CENTISECONDS_PER_SECOND)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def _time_interval(start: float, end: float) -> tuple[str, str]:
    start_cs = max(0, round(start * _CENTISECONDS_PER_SECOND))
    end_cs = max(start_cs + 1, round(end * _CENTISECONDS_PER_SECOND))
    return _time_from_centiseconds(start_cs), _time_from_centiseconds(end_cs)


def _ass_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", r"\N")
    )


def _position(value: object) -> float:
    if isinstance(value, str):
        try:
            return float(_NAMED_POSITIONS[value])
        except KeyError as error:
            raise ValueError("字幕位置必须是 bottom、center、top 或 0 到 100 的数字。") from error
    if isinstance(value, bool):
        raise ValueError("字幕位置必须是 bottom、center、top 或 0 到 100 的数字。")
    try:
        position = float(value)
    except (OverflowError, TypeError, ValueError) as error:
        raise ValueError("字幕位置必须是 bottom、center、top 或 0 到 100 的数字。") from error
    if not math.isfinite(position) or not 0 <= position <= 100:
        raise ValueError("字幕位置必须是 0 到 100 之间的有限数值。")
    return position


def _cue_values(cue: object) -> tuple[float, float, str]:
    try:
        if isinstance(cue, Mapping):
            start_value, end_value, text_value = cue["start"], cue["end"], cue["text"]
        else:
            start_value = getattr(cue, "start")
            end_value = getattr(cue, "end")
            text_value = getattr(cue, "text")
        start, end = float(start_value), float(end_value)
        text = str(text_value)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
        raise ValueError("字幕条目必须包含有效的 start、end 和 text。") from error
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise ValueError("字幕时间必须是有限值，且结束时间必须晚于开始时间。")
    if not text.strip():
        raise ValueError("字幕内容不能为空。")
    return start, end, text


def _font_size(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("字号必须是 1 到 300 之间的整数。")
    try:
        size = float(value)
    except (OverflowError, TypeError, ValueError) as error:
        raise ValueError("字号必须是 1 到 300 之间的整数。") from error
    if not math.isfinite(size) or not size.is_integer() or not 1 <= size <= 300:
        raise ValueError("字号必须是 1 到 300 之间的整数。")
    return int(size)


def _serialize(cues: Iterable[SubtitleCue], preset: str, font_size: object, position: object) -> str:
    try:
        style = ASS_PRESETS[preset].copy()
    except (KeyError, TypeError) as error:
        raise ValueError(f"未知 ASS 样式预设：{preset}") from error
    style["font_size"] = _font_size(style["font_size"] if font_size is None else font_size)
    location = _position(style["position"] if position is None else position)
    y = round(_PLAY_RES_Y * location / 100)

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {_PLAY_RES_X}",
        f"PlayResY: {_PLAY_RES_Y}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,{style['font_name']},{style['font_size']},{style['primary_color']},&H000000FF,{style['outline_color']},{style['back_color']},{style['bold']},0,0,0,100,100,0,0,1,{style['outline']:g},{style['shadow']},5,24,24,24,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        start, end, text = _cue_values(cue)
        if not text or end <= 0:
            continue
        start_time, end_time = _time_interval(max(0.0, start), end)
        if start_time == end_time:
            continue
        lines.append(
            f"Dialogue: 0,{start_time},{end_time},Caption,,0,0,0,,"
            f"{{\\an5\\pos({_PLAY_RES_X // 2},{y})}}{_ass_text(text)}"
        )
    return "\n".join(lines) + "\n"


def export_ass(
    cues: Iterable[SubtitleCue],
    path: str | Path,
    *,
    preset: str = "simple",
    font_size: int | None = None,
    position: str | int | float | None = None,
) -> Path:
    """将字幕写为 ASS v4+ 文件并返回输出路径。"""

    target = Path(path)
    content = _serialize(cues, preset, font_size, position)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


__all__ = ["ASS_PRESETS", "export_ass"]
