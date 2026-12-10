"""字幕样式的默认值与输入校验。"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping

DEFAULT_STYLE = {
    "font_family": "Noto Sans CJK SC",
    "font_size": 40,
    "color": "#FFFFFF",
    "outline_color": "#101010",
    "outline_width": 2.5,
    "background_color": "#000000",
    "background_opacity": 0,
    "margin_horizontal": 10,
    "margin_vertical": 4,
    "position_x": 50,
    "position_y": 92,
}

_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")


def _number(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label}必须是数字")
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}必须是数字") from error
    if not math.isfinite(result):
        raise ValueError(f"{label}必须是有限数值")
    return result


def _integer(value: object, label: str, minimum: int, maximum: int) -> int:
    number = _number(value, label)
    if not number.is_integer() or not minimum <= number <= maximum:
        raise ValueError(f"{label}必须是 {minimum} 到 {maximum} 之间的整数")
    return int(number)


def normalize_style(value: object | None) -> dict[str, str | int | float]:
    """返回包含全部字段的样式字典，并校验可安全用于预览和 ASS 的值。"""

    if value is None:
        source: Mapping[str, object] = {}
    elif isinstance(value, Mapping):
        source = value
    else:
        raise ValueError("字幕样式格式无效")

    style: dict[str, str | int | float] = dict(DEFAULT_STYLE)
    for key in style:
        if key in source:
            style[key] = source[key]  # type: ignore[assignment]

    font_family = style["font_family"]
    if not isinstance(font_family, str):
        raise ValueError("字体名称必须是文本")
    font_family = font_family.strip()
    if not font_family or len(font_family) > 100 or any(
        character in font_family for character in ",\r\n"
    ) or any(ord(character) < 32 for character in font_family):
        raise ValueError("字体名称不能为空，且不能包含逗号或换行")
    style["font_family"] = font_family

    style["font_size"] = _integer(style["font_size"], "字号", 8, 200)
    style["background_opacity"] = _integer(
        style["background_opacity"], "背景不透明度", 0, 100
    )
    style["margin_horizontal"] = _integer(
        style["margin_horizontal"], "背景水平边距", 0, 100
    )
    style["margin_vertical"] = _integer(
        style["margin_vertical"], "背景垂直边距", 0, 100
    )
    style["position_x"] = _integer(style["position_x"], "水平位置", 0, 100)
    style["position_y"] = _integer(style["position_y"], "垂直位置", 0, 100)

    outline_width = _number(style["outline_width"], "描边宽度")
    if not 0 <= outline_width <= 12:
        raise ValueError("描边宽度必须是 0 到 12 之间的数字")
    style["outline_width"] = round(outline_width, 1)

    for key, label in (("color", "文字颜色"), ("outline_color", "描边颜色"), ("background_color", "背景颜色")):
        color = style[key]
        if not isinstance(color, str) or not _COLOR.fullmatch(color):
            raise ValueError(f"{label}必须使用 #RRGGBB 格式")
        style[key] = color.upper()

    return style


__all__ = ["DEFAULT_STYLE", "normalize_style"]
