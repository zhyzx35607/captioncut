"""基于 FFmpeg sidechaincompress 的多音轨旁白压低。"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Sequence


class AudioDuckingError(ValueError):
    """自动压低参数、音轨信息或 FFmpeg 操作错误。"""


@dataclass(frozen=True)
class AudioStream:
    """输入媒体中的一条音频流；index 是从 0 开始的音频流序号。"""

    index: int
    codec: str
    channels: int | None = None
    sample_rate: int | None = None
    language: str | None = None
    title: str | None = None


def _binary(name: str) -> str:
    executable = shutil.which(name)
    if executable is None:
        raise AudioDuckingError(f"找不到 {name}，请先安装 FFmpeg 并确保它在 PATH 中。")
    return executable


def probe_audio_streams(video: str | Path) -> list[AudioStream]:
    """读取输入文件中的音频流，返回供轨道选择器使用的简明信息。"""

    source = Path(video).expanduser()
    if not source.is_file():
        raise AudioDuckingError(f"媒体文件不存在：{source}")
    result = subprocess.run(
        [
            _binary("ffprobe"),
            "-v", "error",
            "-select_streams", "a",
            "-show_entries", "stream=codec_name,channels,sample_rate:stream_tags=language,title",
            "-of", "json",
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise AudioDuckingError(f"无法读取音轨信息：{result.stderr.strip() or 'ffprobe 执行失败'}")
    try:
        data = json.loads(result.stdout)
        streams = data["streams"]
        if not isinstance(streams, list):
            raise TypeError
        return [
            AudioStream(
                index=index,
                codec=str(stream.get("codec_name") or "未知编码"),
                channels=_optional_int(stream.get("channels")),
                sample_rate=_optional_int(stream.get("sample_rate")),
                language=_tag(stream, "language"),
                title=_tag(stream, "title"),
            )
            for index, stream in enumerate(streams)
            if isinstance(stream, dict)
        ]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise AudioDuckingError("ffprobe 未返回有效的音轨列表。") from error


def _optional_int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _tag(stream: dict[str, object], name: str) -> str | None:
    tags = stream.get("tags")
    if not isinstance(tags, dict):
        return None
    value = tags.get(name)
    return str(value) if value else None


def _track_index(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AudioDuckingError(f"{name}必须是大于或等于 0 的音轨序号。")
    return value


def _number(value: object, name: str) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as error:
        raise AudioDuckingError(f"{name}必须是数字。") from error
    if not math.isfinite(number):
        raise AudioDuckingError(f"{name}必须是有效的有限数值。")
    return number


def _label(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_]+", value) is None:
        raise AudioDuckingError("FFmpeg 输出标签只能包含字母、数字和下划线。")
    return value


def audio_ducking_graph(
    voice_track: int,
    music_tracks: Sequence[int],
    amount_db: float = 12,
    recovery_seconds: float = 0.6,
    *,
    attack_ms: float = 20,
    output_label: str = "audio_ducked",
) -> str:
    """生成可传给 FFmpeg ``-filter_complex`` 的旁白压低混音图。

    ``voice_track`` 和 ``music_tracks`` 是输入中从 0 开始的音频流序号。
    图会保留旁白，把所有背景轨先混音，再由旁白作 sidechain 控制背景压缩，
    最终将旁白和压低后的背景混为一个输出。FFmpeg 应将 ``[output_label]``
    映射为成片音轨。压低幅度映射为 compressor ratio（1 到 20），实际增益
    还会随旁白响度变化；恢复时长直接对应压缩器 release。
    """

    voice = _track_index(voice_track, "旁白轨道序号")
    if isinstance(music_tracks, (str, bytes)) or not isinstance(music_tracks, Sequence):
        raise AudioDuckingError("背景音乐轨道必须是音轨序号列表。")
    music = [_track_index(index, "背景音乐轨道序号") for index in music_tracks]
    if not music:
        raise AudioDuckingError("自动压低需要至少一条独立的背景音乐轨道。")
    if len(set(music)) != len(music):
        raise AudioDuckingError("背景音乐轨道不能重复选择。")
    if voice in music:
        raise AudioDuckingError("旁白轨道不能同时作为背景音乐轨道。")

    amount = _number(amount_db, "压低幅度")
    if not 0 <= amount <= 30:
        raise AudioDuckingError("压低幅度必须在 0 到 30 dB 之间。")
    recovery = _number(recovery_seconds, "恢复时长")
    # FFmpeg sidechaincompress accepts release values up to 9000 ms.
    if not 0.05 <= recovery <= 9:
        raise AudioDuckingError("恢复时长必须在 0.05 到 9 秒之间。")
    attack = _number(attack_ms, "压低启动时长")
    if not 1 <= attack <= 2000:
        raise AudioDuckingError("压低启动时长必须在 1 到 2000 毫秒之间。")
    output = _label(output_label)

    prefix = f"duck_{output}"
    voice_main, voice_sidechain = f"{prefix}_voice", f"{prefix}_sc"
    music_input, music_ducked = f"{prefix}_music", f"{prefix}_reduced"
    parts = [f"[0:a:{voice}]asplit=2[{voice_main}][{voice_sidechain}]"]
    if len(music) == 1:
        parts.append(f"[0:a:{music[0]}]anull[{music_input}]")
    else:
        music_inputs = "".join(f"[0:a:{index}]" for index in music)
        parts.append(
            f"{music_inputs}amix=inputs={len(music)}:duration=longest:normalize=0[{music_input}]"
        )

    # sidechaincompress 的 threshold=0.03（约 -30 dBFS）适用于常见旁白响度；
    # 将 dB 调节映射到 1..20 的压缩比，避免越过 FFmpeg 的 ratio 上限。
    ratio = min(20.0, 10 ** (amount / 20))
    parts.append(
        f"[{music_input}][{voice_sidechain}]sidechaincompress="
        f"threshold=0.03:ratio={ratio:.6f}:attack={attack:.3f}:"
        f"release={recovery * 1000:.3f}:makeup=1:knee=2.828:detection=rms"
        f"[{music_ducked}]"
    )
    parts.append(
        f"[{voice_main}][{music_ducked}]amix=inputs=2:duration=longest:normalize=0[{output}]"
    )
    return ";".join(parts)


def _media_duration(video: Path) -> float:
    result = subprocess.run(
        [
            _binary("ffprobe"),
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        duration = float(result.stdout.strip())
    except ValueError as error:
        raise AudioDuckingError("无法读取媒体时长。") from error
    if result.returncode or not math.isfinite(duration) or duration <= 0:
        raise AudioDuckingError(f"无法读取媒体时长：{result.stderr.strip() or 'ffprobe 执行失败'}")
    return duration


def render_audio_ducking_preview(
    video: str | os.PathLike[str],
    output: str | os.PathLike[str],
    start: float | None = None,
    end: float | None = None,
    voice_track: int = 0,
    music_tracks: Sequence[int] | None = None,
    amount_db: float = 12,
    recovery_seconds: float = 0.6,
    *,
    attack_ms: float = 20,
) -> Path:
    """导出应用当前自动压低参数的 AAC 试听片段，输入素材保持不变。"""

    source = Path(video).expanduser()
    target = Path(output).expanduser()
    if not source.is_file():
        raise AudioDuckingError(f"媒体文件不存在：{source}")
    if target.resolve() == source.resolve() or (
        target.exists() and os.path.samefile(source, target)
    ):
        raise AudioDuckingError("试听文件路径不能与输入媒体相同。")

    streams = probe_audio_streams(source)
    if music_tracks is None:
        music_tracks = [stream.index for stream in streams if stream.index != voice_track]
    graph = audio_ducking_graph(
        voice_track,
        music_tracks,
        amount_db,
        recovery_seconds,
        attack_ms=attack_ms,
        output_label="audio_ducked",
    )
    if any(index >= len(streams) for index in [voice_track, *music_tracks]):
        raise AudioDuckingError("选择的音轨不存在，请重新选择旁白和背景音乐轨道。")

    duration = _media_duration(source)
    try:
        clip_start = 0.0 if start is None else float(start)
        clip_end = duration if end is None else float(end)
    except (TypeError, ValueError) as error:
        raise AudioDuckingError("试听起止时间必须是数字。") from error
    if not math.isfinite(clip_start) or clip_start < 0:
        raise AudioDuckingError("试听起点必须是大于或等于 0 的有效秒数。")
    if not math.isfinite(clip_end) or clip_end <= clip_start or clip_end > duration + 0.001:
        raise AudioDuckingError(f"试听终点必须大于起点且不超过媒体时长 {duration:.3f} 秒。")

    ffmpeg = _binary("ffmpeg")
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=".m4a", dir=target.parent
    )
    os.close(descriptor)
    temporary_output = Path(temporary_name)
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if clip_start:
        command.extend(["-ss", f"{clip_start:.3f}"])
    command.extend(
        [
            "-i", str(source.resolve()),
            "-t", f"{clip_end - clip_start:.3f}",
            "-filter_complex", graph,
            "-map", "[audio_ducked]",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(temporary_output),
        ]
    )
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode:
            raise AudioDuckingError(f"生成自动压低试听失败：{result.stderr.strip() or 'FFmpeg 执行失败'}")
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise AudioDuckingError("FFmpeg 没有生成有效的自动压低试听音频。")
        os.replace(temporary_output, target)
    finally:
        temporary_output.unlink(missing_ok=True)
    return target


__all__ = [
    "AudioDuckingError",
    "AudioStream",
    "audio_ducking_graph",
    "probe_audio_streams",
    "render_audio_ducking_preview",
]
