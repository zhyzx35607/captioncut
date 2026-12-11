"""内置字幕样式和系统字体目录。"""

from __future__ import annotations

import subprocess

from ..subtitle_styles import DEFAULT_STYLE, normalize_style


_STYLE_PRESETS = (
    (
        "classic",
        "经典白字",
        {
            "font_size": 40,
            "color": "#FFFFFF",
            "background_opacity": 0,
        },
    ),
    (
        "yellow",
        "醒目黄字",
        {
            "font_size": 42,
            "color": "#FFE34D",
            "outline_color": "#101010",
            "outline_width": 3,
            "background_opacity": 0,
        },
    ),
    (
        "soft-box",
        "半透明底板",
        {
            "font_size": 40,
            "color": "#FFFFFF",
            "background_color": "#000000",
            "background_opacity": 68,
        },
    ),
    (
        "solid-box",
        "纯色底板",
        {
            "font_size": 40,
            "color": "#FFFFFF",
            "background_color": "#18304A",
            "background_opacity": 100,
        },
    ),
)


def list_styles() -> list[dict[str, object]]:
    """返回经典白字、醒目黄字、半透明底板和纯色底板样式。"""

    return [
        {
            "id": style_id,
            "name": name,
            "style": normalize_style(DEFAULT_STYLE | overrides),
        }
        for style_id, name, overrides in _STYLE_PRESETS
    ]


def available_fonts() -> list[str]:
    """从 fontconfig 读取已安装的中文字体及常见西文字体。"""

    try:
        result = subprocess.run(
            ["fc-list", "--format", "%{family[0]}\t%{lang}\n"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return []
    if result.returncode != 0:
        return []

    cjk_fonts: set[str] = set()
    common_fonts: set[str] = set()
    for line in result.stdout.splitlines():
        family, separator, languages = line.partition("\t")
        family = family.strip()
        if not separator or not family:
            continue
        language_tags = set(languages.split("|"))
        if language_tags.intersection({"zh-cn", "zh-sg", "zh-tw", "zh-hk", "ja", "ko"}):
            cjk_fonts.add(family)
        elif any(kind in family.casefold() for kind in ("sans", "serif", "mono")):
            common_fonts.add(family)

    return sorted(cjk_fonts, key=str.casefold)[:24] + sorted(common_fonts, key=str.casefold)[:24]


__all__ = ["available_fonts", "list_styles"]
