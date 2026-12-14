"""从视频完整提取音轨，并转换为常见音频格式。"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Literal

from .._ffmpeg import missing_ffmpeg_message

AudioFormat = Literal["wav", "mp3", "aac"]


class AudioExportError(RuntimeError):
    """可直接展示给命令行或网页用户的音轨导出错误。"""


def _audio_duration(info: dict[str, object]) -> float:
    streams = info.get("streams", [])
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise ValueError("没有音轨")
    stream = streams[0]

    duration = stream.get("duration")
    try:
        parsed = float(duration)
    except (TypeError, ValueError):
        parsed = 0
    if math.isfinite(parsed) and parsed > 0:
        return parsed

    try:
        ticks = int(stream["duration_ts"])
        duration = float(ticks * Fraction(str(stream["time_base"])))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        duration = 0
    if math.isfinite(duration) and duration > 0:
        return duration

    # Some containers omit stream timing fields; retain a last-resort fallback.
    container = info.get("format", {})
    try:
        duration = float(container["duration"]) if isinstance(container, dict) else 0
    except (KeyError, TypeError, ValueError):
        duration = 0
    if math.isfinite(duration) and duration > 0:
        return duration
    raise ValueError("没有有效的音轨时长")


def _binary(name: str) -> str:
    executable = shutil.which(name)
    if executable is None:
        raise AudioExportError(missing_ffmpeg_message(name))
    return executable


def _probe(video: str | os.PathLike[str]) -> tuple[Path, float]:
    source = Path(video).expanduser()
    if not source.is_file():
        raise AudioExportError(f"视频文件不存在：{source}")
    result = subprocess.run(
        [
            _binary("ffprobe"),
            "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "stream=duration,duration_ts,time_base:format=duration",
            "-of", "json",
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise AudioExportError(f"无法读取视频音轨：{result.stderr.strip() or 'ffprobe 执行失败'}")
    try:
        info = json.loads(result.stdout)
        duration = _audio_duration(info)
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, IndexError) as error:
        raise AudioExportError("输入文件没有可读取的音轨或音轨时长。") from error
    if not math.isfinite(duration) or duration <= 0:
        raise AudioExportError("音轨时长无效。")
    return source, duration


def audio_duration(video: str | os.PathLike[str]) -> float:
    """返回第一个音轨的时长，单位为秒。"""

    return _probe(video)[1]


def _audio_format(output: Path, audio_format: str | None) -> tuple[AudioFormat, str]:
    aliases = {"m4a": "aac"}
    selected = aliases.get(audio_format.lower(), audio_format.lower()) if audio_format else aliases.get(output.suffix.lower().lstrip("."), output.suffix.lower().lstrip("."))
    if selected not in {"wav", "mp3", "aac"}:
        raise AudioExportError("音频格式请选择 wav、mp3 或 aac。")
    allowed_suffixes = {"aac": {".aac", ".m4a"}, "wav": {".wav"}, "mp3": {".mp3"}}
    if output.suffix.lower() not in allowed_suffixes[selected]:
        extensions = " 或 ".join(sorted(allowed_suffixes[selected]))
        raise AudioExportError(f"{selected.upper()} 输出路径扩展名应为 {extensions}。")
    if selected == "aac" and output.suffix.lower() == ".aac":
        muxer = "adts"
    elif selected == "aac":
        muxer = "ipod"
    else:
        muxer = selected
    return selected, muxer  # type: ignore[return-value]


def export_audio(
    video: str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    format: AudioFormat | str | None = None,
) -> Path:
    """提取完整音轨并编码为 WAV、MP3 或 AAC，返回导出文件路径。

    AAC 可写成 ADTS ``.aac``，也可封装为常见的 ``.m4a`` 文件。已有目标
    文件会在成功导出后替换，失败时保留原文件；源视频不会被覆盖。
    """

    source, _ = _probe(video)
    target = Path(output).expanduser()
    selected, muxer = _audio_format(target, format)
    if target.resolve() == source.resolve() or (target.exists() and os.path.samefile(source, target)):
        raise AudioExportError("音频输出路径不能与输入视频相同，以免覆盖源文件。")

    ffmpeg = _binary("ffmpeg")
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=target.suffix, dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    command = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(source), "-map", "0:a:0", "-vn", "-c:a"]
    if selected == "wav":
        command.extend(["pcm_s16le", "-ar", "44100"])
    elif selected == "mp3":
        command.extend(["libmp3lame", "-q:a", "2"])
    else:
        command.extend(["aac", "-b:a", "192k"])
    command.extend(["-f", muxer, str(temporary)])
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            message = result.stderr.strip() or "FFmpeg 无法导出音轨。"
            raise AudioExportError(f"音轨导出失败：{message}")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise AudioExportError("FFmpeg 未生成有效的音频文件。")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
