"""SRT 和 WebVTT 字幕文件转换。"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from .srt import SubtitleCue, read_srt, write_srt
from .vtt import read_vtt, write_vtt


def _format_for_path(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".srt":
        return "srt"
    if suffix == ".vtt":
        return "vtt"
    raise ValueError("字幕格式转换仅支持 .srt 和 .vtt 文件。")


def _read_cues(path: Path, subtitle_format: str) -> list[SubtitleCue]:
    try:
        return read_srt(path) if subtitle_format == "srt" else read_vtt(path)
    except (OSError, UnicodeError, ValueError) as error:
        raise ValueError(f"无效的输入字幕文件“{path}”：{error}") from error


def convert_subtitle_file(source: str | Path, target: str | Path) -> Path:
    """按文件扩展名在 SRT 与 WebVTT 之间转换并返回目标路径。"""

    source_path = Path(source)
    target_path = Path(target)
    try:
        source_format = _format_for_path(source_path)
    except ValueError as error:
        raise ValueError(f"无效的输入字幕文件“{source_path}”：{error}") from error
    try:
        target_format = _format_for_path(target_path)
    except ValueError as error:
        raise ValueError(f"无效的输出字幕文件“{target_path}”：{error}") from error
    if source_format == target_format:
        raise ValueError(
            f"输入和输出必须使用不同的字幕格式（.srt 与 .vtt）；"
            f"输入字幕文件“{source_path}”无法转换为相同格式。"
        )
    if source_path.resolve() == target_path.resolve():
        raise ValueError(f"输出字幕文件不能覆盖输入文件“{source_path}”。")

    cues = _read_cues(source_path, source_format)
    if target_format == "srt":
        return write_srt(cues, target_path)
    return write_vtt(cues, target_path)


def convert_subtitle_files(
    sources: Iterable[str | Path],
    output_directory: str | Path,
    *,
    target_format: str | None = None,
) -> list[Path]:
    """批量转换字幕并返回输出路径，默认将每个输入转换为另一种格式。

    ``target_format`` 可以是 ``srt``、``.srt``、``vtt`` 或 ``.vtt``。
    所有输入会先完成格式、路径和内容校验，再开始写出，避免无效输入
    导致部分批次已转换。
    """

    source_paths = [Path(source) for source in sources]
    if not source_paths:
        raise ValueError("批量转换至少需要一个输入字幕文件。")

    normalized_target_format: str | None = None
    if target_format is not None:
        normalized_target_format = str(target_format).lower().removeprefix(".")
        if normalized_target_format not in {"srt", "vtt"}:
            raise ValueError(f"无效的输出字幕格式“{target_format}”：仅支持 .srt 和 .vtt。")

    output_dir = Path(output_directory)
    prepared: list[tuple[Path, Path, str, str]] = []
    output_keys: set[Path] = set()
    source_keys: set[Path] = set()

    for source_path in source_paths:
        try:
            source_format = _format_for_path(source_path)
        except ValueError as error:
            raise ValueError(f"无效的输入字幕文件“{source_path}”：{error}") from error
        destination_format = normalized_target_format or (
            "vtt" if source_format == "srt" else "srt"
        )
        if destination_format == source_format:
            raise ValueError(
                f"输入字幕文件“{source_path}”已经是 .{destination_format} 格式，"
                "无法转换为相同格式。"
            )

        target_path = output_dir / f"{source_path.stem}.{destination_format}"
        source_key = source_path.resolve()
        target_key = target_path.resolve()
        if target_key == source_key:
            raise ValueError(f"输入字幕文件“{source_path}”的输出路径不能覆盖输入文件。")
        if target_key in output_keys:
            raise ValueError(
                f"输入字幕文件“{source_path}”与其他输入生成了相同的输出路径“{target_path}”。"
            )
        output_keys.add(target_key)
        source_keys.add(source_key)
        prepared.append((source_path, target_path, source_format, destination_format))

    for source_path, target_path, _, _ in prepared:
        if target_path.resolve() in source_keys:
            raise ValueError(
                f"输入字幕文件“{source_path}”的输出路径“{target_path}”会覆盖本批次输入文件。"
            )

    converted: list[tuple[Path, Path, str, list[SubtitleCue]]] = []
    for source_path, target_path, source_format, destination_format in prepared:
        cues = _read_cues(source_path, source_format)
        converted.append((source_path, target_path, destination_format, cues))

    results = []
    for source_path, target_path, destination_format, cues in converted:
        try:
            if destination_format == "srt":
                result = write_srt(cues, target_path)
            else:
                result = write_vtt(cues, target_path)
        except OSError as error:
            raise ValueError(
                f"无法写入输入字幕文件“{source_path}”对应的输出文件“{target_path}”：{error}"
            ) from error
        results.append(result)
    return results
