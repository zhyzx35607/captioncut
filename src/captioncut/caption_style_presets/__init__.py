"""字幕样式预设的本地持久化。"""

from __future__ import annotations

import json
import re
import secrets
from pathlib import Path
from typing import Any

from ..subtitle_styles import DEFAULT_STYLE, normalize_style


class PresetStore:
    """将命名字幕样式及默认预设保存到一个 JSON 文件。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()

    def list(self) -> list[dict[str, Any]]:
        presets, _ = self._read()
        return presets

    def default_id(self) -> str | None:
        _, default_id = self._read()
        return default_id

    def save(self, name: object, style: object) -> dict[str, Any]:
        preset_name = _preset_name(name)
        normalized_style = normalize_style(style)
        presets, default_id = self._read()
        self._ensure_unique_name(presets, preset_name)
        preset = {
            "id": secrets.token_hex(6),
            "name": preset_name,
            "style": normalized_style,
        }
        presets.append(preset)
        self._write(presets, default_id)
        return preset

    def rename(self, preset_id: str, name: object) -> dict[str, Any]:
        preset_name = _preset_name(name)
        presets, default_id = self._read()
        preset = self._find(presets, preset_id)
        self._ensure_unique_name(presets, preset_name, excluding=preset_id)
        preset["name"] = preset_name
        self._write(presets, default_id)
        return preset

    def delete(self, preset_id: str) -> list[dict[str, Any]]:
        presets, default_id = self._read()
        if not any(preset["id"] == preset_id for preset in presets):
            raise ValueError("字幕样式预设不存在")
        remaining = [preset for preset in presets if preset["id"] != preset_id]
        self._write(remaining, None if default_id == preset_id else default_id)
        return remaining

    def set_default(self, preset_id: str | None) -> None:
        presets, _ = self._read()
        if preset_id is not None and not any(preset["id"] == preset_id for preset in presets):
            raise ValueError("字幕样式预设不存在")
        self._write(presets, preset_id)

    def _read(self) -> tuple[list[dict[str, Any]], str | None]:
        if not self.path.is_file():
            return [], None
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("presets"), list):
            raise ValueError("字幕样式预设文件格式无效")

        presets: list[dict[str, Any]] = []
        for item in data["presets"]:
            if not isinstance(item, dict):
                raise ValueError("字幕样式预设格式无效")
            preset_id = item.get("id")
            if not isinstance(preset_id, str) or not preset_id:
                raise ValueError("字幕样式预设缺少有效编号")
            presets.append({
                "id": preset_id,
                "name": _preset_name(item.get("name")),
                "style": normalize_style(item.get("style", DEFAULT_STYLE)),
            })
        default_id = data.get("default_id")
        if not isinstance(default_id, str) or not any(
            preset["id"] == default_id for preset in presets
        ):
            default_id = None
        return presets, default_id

    def _write(self, presets: list[dict[str, Any]], default_id: str | None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"presets": presets, "default_id": default_id}
        temporary = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}.tmp")
        try:
            temporary.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _find(presets: list[dict[str, Any]], preset_id: str) -> dict[str, Any]:
        preset = next((item for item in presets if item["id"] == preset_id), None)
        if preset is None:
            raise ValueError("字幕样式预设不存在")
        return preset

    @staticmethod
    def _ensure_unique_name(
        presets: list[dict[str, Any]], name: str, excluding: str | None = None
    ) -> None:
        if any(
            preset["id"] != excluding
            and str(preset["name"]).casefold() == name.casefold()
            for preset in presets
        ):
            raise ValueError("已存在同名字幕样式预设")


def _preset_name(value: object) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(value or "")).strip()
    if not name or len(name) > 48:
        raise ValueError("预设名称不能为空且不能超过 48 个字符")
    return name


__all__ = ["PresetStore"]
