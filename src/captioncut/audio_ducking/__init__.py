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
    if isinstance(value, bool):
        raise AudioDuckingError(f"{name}必须是数字。")
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError) as error:
        raise AudioDuckingError(f"{name}必须是数字。") from error
    if not math.isfinite(number):
        raise AudioDuckingError(f"{name}必须是有效的有限数值。")
    return number


def _label(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_]+", value) is None:
        raise AudioDuckingError("FFmpeg 输出标签只能包含字母、数字和下划线。")
    return value


def _speech_intervals(
    value: Sequence[tuple[float, float]] | None,
    duration: float | None,
) -> list[tuple[float, float]] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise AudioDuckingError("字幕人声区间必须是起点和终点组成的列表。")
    if duration is None:
        raise AudioDuckingError("按字幕区间压低时必须提供成片片段时长。")

    clipped: list[tuple[float, float]] = []
    for interval in value:
        if isinstance(interval, (str, bytes)) or not isinstance(interval, Sequence) or len(interval) != 2:
            raise AudioDuckingError("每个字幕人声区间都必须包含起点和终点。")
        start = _number(interval[0], "字幕人声区间起点")
        end = _number(interval[1], "字幕人声区间终点")
        if end <= start:
            raise AudioDuckingError("字幕人声区间终点必须大于起点。")
        visible_start = max(0.0, start)
        visible_end = min(duration, end)
        if visible_end > visible_start:
            clipped.append((visible_start, visible_end))

    merged: list[tuple[float, float]] = []
    for start, end in sorted(clipped):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def audio_ducking_graph(
    voice_track: int,
    music_tracks: Sequence[int],
    amount_db: float = 12,
    recovery_seconds: float = 0.6,
    *,
    attack_ms: float = 20,
    music_input_index: int = 0,
    music_volume: float = 1.0,
    music_fade_in: float = 0,
    music_fade_out: float = 0,
    clip_duration: float | None = None,
    speech_intervals: Sequence[tuple[float, float]] | None = None,
    output_label: str = "audio_ducked",
) -> str:
    """生成可传给 FFmpeg ``-filter_complex`` 的旁白压低混音图。

    ``voice_track`` 和 ``music_tracks`` 是音频流序号；旁白来自输入 0，背景
    音乐默认也来自输入 0，外部音乐文件可指定 ``music_input_index=1``。
    图先混合背景轨并应用音量及渐变，再由旁白作 sidechain 控制背景压缩，
    最终将旁白和压低后的背景混为一个输出。压低幅度映射为 compressor ratio
    （1 到 20），实际增益还会随旁白响度变化；恢复时长对应压缩器 release。
    背景音乐音量是 0 到 2 的线性倍率；渐变秒数按输出片段时间轴计算。
    """

    voice = _track_index(voice_track, "旁白轨道序号")
    music_input = _track_index(music_input_index, "背景音乐输入序号")
    if isinstance(music_tracks, (str, bytes)) or not isinstance(music_tracks, Sequence):
        raise AudioDuckingError("背景音乐轨道必须是音轨序号列表。")
    music = [_track_index(index, "背景音乐轨道序号") for index in music_tracks]
    if not music:
        raise AudioDuckingError("自动压低需要至少一条独立的背景音乐轨道。")
    if len(set(music)) != len(music):
        raise AudioDuckingError("背景音乐轨道不能重复选择。")
    if music_input == 0 and voice in music:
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
    volume = _number(music_volume, "背景音乐音量")
    if not 0 <= volume <= 2:
        raise AudioDuckingError("背景音乐音量必须在 0 到 2 之间。")
    fade_in = _number(music_fade_in, "背景音乐淡入时长")
    fade_out = _number(music_fade_out, "背景音乐淡出时长")
    if fade_in < 0 or fade_out < 0:
        raise AudioDuckingError("背景音乐淡入淡出时长不能小于 0 秒。")
    duration = None if clip_duration is None else _number(clip_duration, "成片片段时长")
    if (fade_in or fade_out) and (duration is None or duration <= 0):
        raise AudioDuckingError("设置背景音乐淡入淡出时必须提供大于 0 的成片片段时长。")
    if duration is not None and (duration <= 0 or fade_in + fade_out > duration + 1e-9):
        raise AudioDuckingError("背景音乐淡入和淡出时长之和不能超过成片片段时长。")
    intervals = _speech_intervals(speech_intervals, duration)
    output = _label(output_label)

    prefix = f"duck_{output}"
    voice_main, voice_sidechain = f"{prefix}_voice", f"{prefix}_sc"
    music_source, music_controlled, music_ducked = (
        f"{prefix}_music", f"{prefix}_levelled", f"{prefix}_reduced"
    )
    if intervals is None:
        parts = [f"[0:a:{voice}]asplit=2[{voice_main}][{voice_sidechain}]"]
    else:
        parts = [f"[0:a:{voice}]anull[{voice_main}]"]
    music_streams = "".join(f"[{music_input}:a:{index}]" for index in music)
    if len(music) == 1:
        parts.append(f"{music_streams}anull[{music_source}]")
    else:
        parts.append(
            f"{music_streams}amix=inputs={len(music)}:duration=longest:normalize=0[{music_source}]"
        )

    music_filters = [f"volume={volume:.6f}"]
    if fade_in:
        music_filters.append(f"afade=t=in:st=0:d={fade_in:.6f}")
    if fade_out:
        assert duration is not None
        music_filters.append(
            f"afade=t=out:st={max(0.0, duration - fade_out):.6f}:d={fade_out:.6f}"
        )
    parts.append(f"[{music_source}]{','.join(music_filters)}[{music_controlled}]")

    # Keep the automatic level detector unchanged when no subtitle timeline is supplied.
    if intervals is None:
        # Threshold is about -30 dBFS. The amount maps to a 1..20 ratio.
        ratio = min(20.0, 10 ** (amount / 20))
        parts.append(
            f"[{music_controlled}][{voice_sidechain}]sidechaincompress="
            f"threshold=0.03:ratio={ratio:.6f}:attack={attack:.3f}:"
            f"release={recovery * 1000:.3f}:makeup=1:knee=2.828:detection=rms"
            f"[{music_ducked}]"
        )
    elif not intervals:
        parts.append(f"[{music_controlled}]anull[{music_ducked}]")
    else:
        assert duration is not None
        ratio = 20.0
        threshold = 0.03
        # Calibrate the cue level so a steady control signal produces the
        # requested attenuation under the compressor's ratio curve.
        cue_level = threshold * 10 ** (
            amount / (20 * (1 - 1 / ratio))
        )
        if cue_level > 64:
            raise AudioDuckingError("压低幅度超出 FFmpeg 支持的侧链控制范围。")
        commands = ";".join(
            command
            for start, end in intervals
            for command in (
                f"{start:.6f} volume@caption_cue volume {cue_level:.6f}",
                f"{end:.6f} volume@caption_cue volume 0",
            )
        )
        parts.append(
            f"aevalsrc=1:s=48000:n=480:d={duration:.6f}:c=mono,"
            f"asendcmd=c='{commands}',volume@caption_cue=0[{voice_sidechain}]"
        )
        parts.append(
            f"[{music_controlled}][{voice_sidechain}]sidechaincompress="
            f"threshold={threshold:.6f}:ratio={ratio:.6f}:attack={attack:.3f}:"
            f"release={recovery * 1000:.3f}:makeup=1:knee=1:detection=peak"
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
    music_file: str | os.PathLike[str] | None = None,
    music_volume: float = 1.0,
    music_fade_in: float = 0,
    music_fade_out: float = 0,
    speech_intervals: Sequence[tuple[float, float]] | None = None,
) -> Path:
    """导出当前旁白和背景音乐设置的 AAC 试听片段，输入素材保持不变。

    ``music_file`` 可指定额外音乐文件；该音频会循环铺满试听片段。
    未指定时，从视频内选择背景音乐音轨。
    """

    source = Path(video).expanduser()
    target = Path(output).expanduser()
    external_music = Path(music_file).expanduser() if music_file is not None else None
    if not source.is_file():
        raise AudioDuckingError(f"媒体文件不存在：{source}")
    if external_music is not None and not external_music.is_file():
        raise AudioDuckingError(f"背景音乐文件不存在：{external_music}")
    if target.resolve() == source.resolve() or (
        target.exists() and os.path.samefile(source, target)
    ):
        raise AudioDuckingError("试听文件路径不能与输入媒体相同。")
    if external_music is not None and (
        target.resolve() == external_music.resolve()
        or (target.exists() and os.path.samefile(target, external_music))
    ):
        raise AudioDuckingError("试听文件路径不能与背景音乐文件相同。")

    voice_streams = probe_audio_streams(source)
    music_streams = probe_audio_streams(external_music) if external_music is not None else voice_streams
    if music_tracks is None:
        music_tracks = (
            [music_stream.index for music_stream in music_streams]
            if external_music is not None
            else [stream.index for stream in voice_streams if stream.index != voice_track]
        )
    duration = _media_duration(source)
    clip_start = 0.0 if start is None else _number(start, "试听起点")
    clip_end = duration if end is None else _number(end, "试听终点")
    if not math.isfinite(clip_start) or clip_start < 0:
        raise AudioDuckingError("试听起点必须是大于或等于 0 的有效秒数。")
    if not math.isfinite(clip_end) or clip_end <= clip_start or clip_end > duration + 0.001:
        raise AudioDuckingError(f"试听终点必须大于起点且不超过媒体时长 {duration:.3f} 秒。")

    graph = audio_ducking_graph(
        voice_track,
        music_tracks,
        amount_db,
        recovery_seconds,
        attack_ms=attack_ms,
        music_input_index=1 if external_music is not None else 0,
        music_volume=music_volume,
        music_fade_in=music_fade_in,
        music_fade_out=music_fade_out,
        clip_duration=clip_end - clip_start,
        speech_intervals=speech_intervals,
        output_label="audio_ducked",
    )
    voice_index = _track_index(voice_track, "旁白轨道序号")
    music_indices = [_track_index(index, "背景音乐轨道序号") for index in music_tracks]
    if voice_index >= len(voice_streams) or any(index >= len(music_streams) for index in music_indices):
        raise AudioDuckingError("选择的音轨不存在，请重新选择旁白和背景音乐轨道。")

    ffmpeg = _binary("ffmpeg")
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=".m4a", dir=target.parent
    )
    os.close(descriptor)
    temporary_output = Path(temporary_name)
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if clip_start:
        command.extend(["-ss", f"{clip_start:.6f}"])
    command.extend(["-i", str(source.resolve())])
    if external_music is not None:
        command.extend(["-stream_loop", "-1", "-i", str(external_music.resolve())])
    command.extend(
        [
            "-t", f"{clip_end - clip_start:.6f}",
            "-filter_complex_script", "pipe:0",
            "-map", "[audio_ducked]",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(temporary_output),
        ]
    )
    try:
        result = subprocess.run(command, input=graph, check=False, capture_output=True, text=True)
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
