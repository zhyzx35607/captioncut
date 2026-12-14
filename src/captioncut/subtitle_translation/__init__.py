"""Translate subtitle cues and manage editable bilingual projects."""

from __future__ import annotations

import json
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from ..bilingual_tracks import BilingualTrack, DisplayMode
from ..subtitles import SubtitleCue

LANGUAGES = {
    "zh-CN": "简体中文",
    "en": "英语",
    "zh-TW": "繁体中文",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "it": "意大利语",
    "pt": "葡萄牙语",
    "ru": "俄语",
}

_TRANSLATION_URL = "https://api.mymemory.translated.net/get"
_REQUEST_TIMEOUT = 15
_MAX_CUE_BYTES = 500


def _copy_cues(cues: list[SubtitleCue]) -> list[SubtitleCue]:
    return [SubtitleCue(cue.start, cue.end, cue.text) for cue in cues]


def _validate_language(language: str) -> None:
    if not isinstance(language, str) or language not in LANGUAGES:
        raise ValueError("请选择支持的字幕语言。")


def _validate_languages(source_language: str, target_language: str) -> None:
    _validate_language(source_language)
    _validate_language(target_language)
    if source_language == target_language:
        raise ValueError("源语言与目标语言必须不同。")


def _ensure_not_source_path(target: Path, source_path: Path | None) -> None:
    if source_path is None:
        return
    if target.resolve() == source_path.resolve():
        raise ValueError("输出路径不能覆盖原始字幕文件。")
    try:
        if target.exists() and source_path.exists() and target.samefile(source_path):
            raise ValueError("输出路径不能覆盖原始字幕文件。")
    except OSError:
        pass


@dataclass(slots=True)
class TranslationProject:
    """A translated subtitle track that retains its source timeline."""

    source_language: str
    target_language: str
    source_cues: list[SubtitleCue]
    translations: list[str]
    source_path: Path | None = None

    def __post_init__(self) -> None:
        _validate_languages(self.source_language, self.target_language)
        try:
            self.source_cues = _copy_cues(list(self.source_cues))
        except (AttributeError, TypeError) as error:
            raise ValueError("原始字幕条目无效。") from error
        if isinstance(self.translations, (str, bytes)):
            raise ValueError("译文必须是逐条字幕文本列表。")
        try:
            self.translations = list(self.translations)
        except TypeError as error:
            raise ValueError("译文必须是逐条字幕文本列表。") from error
        if not self.source_cues:
            raise ValueError("翻译项目至少需要一条字幕。")
        if len(self.source_cues) != len(self.translations):
            raise ValueError("原始字幕与译文条目数量必须一致。")
        normalized: list[str] = []
        for index, text in enumerate(self.translations, 1):
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"第 {index} 条译文不能为空。")
            normalized.append(text.strip())
        self.translations = normalized
        if self.source_path is not None:
            self.source_path = Path(self.source_path)

    def edit(self, index: int, text: str) -> None:
        """Replace one translated cue using a zero-based index."""

        if (
            isinstance(index, bool)
            or not isinstance(index, int)
            or not 0 <= index < len(self.translations)
        ):
            raise IndexError("译文条目索引超出范围。")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("译文内容不能为空。")
        self.translations[index] = text.strip()

    def to_track(self) -> BilingualTrack:
        """Build a bilingual track with one-to-one, unchanged cue timings."""

        source_cues = _copy_cues(self.source_cues)
        translated_cues = [
            SubtitleCue(cue.start, cue.end, translation)
            for cue, translation in zip(self.source_cues, self.translations)
        ]
        return BilingualTrack(
            source_cues,
            translated_cues,
            pairs={index: index for index in range(len(source_cues))},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_language": self.source_language,
            "target_language": self.target_language,
            "source_cues": [
                {"start": cue.start, "end": cue.end, "text": cue.text}
                for cue in self.source_cues
            ],
            "translations": list(self.translations),
            "source_path": str(self.source_path) if self.source_path is not None else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TranslationProject:
        if not isinstance(data, dict):
            raise ValueError("翻译项目数据格式无效。")
        try:
            source_cues = [
                SubtitleCue(cue["start"], cue["end"], cue["text"])
                for cue in data["source_cues"]
            ]
            source_path = data.get("source_path")
            if source_path is not None:
                source_path = Path(source_path)
            return cls(
                source_language=data["source_language"],
                target_language=data["target_language"],
                source_cues=source_cues,
                translations=data["translations"],
                source_path=source_path,
            )
        except (KeyError, TypeError) as error:
            raise ValueError("翻译项目数据格式无效。") from error

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        _ensure_not_source_path(target, self.source_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return target

    @classmethod
    def load(cls, path: str | Path) -> TranslationProject:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)

    def export(self, path: str | Path, mode: DisplayMode = "secondary") -> Path:
        target = Path(path)
        _ensure_not_source_path(target, self.source_path)
        return self.to_track().write_srt(target, mode=mode)


def _translate_one(text: str, source_language: str, target_language: str, cue_number: int) -> str:
    query = urlencode(
        {"q": text, "langpair": f"{source_language}|{target_language}"}
    )
    url = f"{_TRANSLATION_URL}?{query}"
    try:
        response = urlopen(url, timeout=_REQUEST_TIMEOUT)
        try:
            payload = json.loads(response.read().decode("utf-8"))
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
    except HTTPError as error:
        raise ValueError(
            f"第 {cue_number} 条字幕翻译服务请求失败（HTTP {error.code}）。"
        ) from None
    except (URLError, TimeoutError, OSError):
        raise ValueError(f"第 {cue_number} 条字幕翻译失败，请检查网络后重试。") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(f"第 {cue_number} 条字幕翻译服务返回了无效数据。") from None

    if not isinstance(payload, dict):
        raise ValueError(f"第 {cue_number} 条字幕翻译服务返回了无效数据。")
    if payload.get("quotaFinished") is True:
        raise ValueError("翻译服务额度已用完，请稍后重试。")
    status = payload.get("responseStatus")
    if status != 200:
        if isinstance(status, int) and not isinstance(status, bool):
            raise ValueError(
                f"第 {cue_number} 条字幕翻译服务返回错误（状态码 {status}）。"
            )
        raise ValueError(f"第 {cue_number} 条字幕翻译服务返回错误。")
    response_data = payload.get("responseData")
    if not isinstance(response_data, dict):
        raise ValueError(f"第 {cue_number} 条字幕翻译服务返回了无效数据。")
    translated_text = response_data.get("translatedText")
    if not isinstance(translated_text, str):
        raise ValueError(f"第 {cue_number} 条字幕没有获得有效译文。")
    translated_text = unescape(translated_text).strip()
    if not translated_text:
        raise ValueError(f"第 {cue_number} 条字幕没有获得有效译文。")
    return translated_text


def translate_cues(
    cues: list[SubtitleCue], source_language: str, target_language: str
) -> TranslationProject:
    """Translate each subtitle cue through MyMemory and return an editable project."""

    _validate_languages(source_language, target_language)
    try:
        source_cues = _copy_cues(list(cues))
    except (AttributeError, TypeError) as error:
        raise ValueError("原始字幕条目无效。") from error
    if not source_cues:
        raise ValueError("至少需要一条字幕才能开始翻译。")
    for index, cue in enumerate(source_cues, 1):
        if len(cue.text.encode("utf-8")) > _MAX_CUE_BYTES:
            raise ValueError(f"第 {index} 条字幕超过 500 字节，无法翻译。")

    translations = [
        _translate_one(cue.text, source_language, target_language, index)
        for index, cue in enumerate(source_cues, 1)
    ]
    return TranslationProject(source_language, target_language, source_cues, translations)


__all__ = ["LANGUAGES", "TranslationProject", "translate_cues"]
