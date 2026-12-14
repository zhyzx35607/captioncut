"""使用 FFmpeg 检测视频音轨中的低音量区间。"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from os import PathLike
from pathlib import Path

from .._ffmpeg import missing_ffmpeg_message
from ..audio_export import AudioExportError, audio_duration
from ..video.render import (
    AudioDuckingError,
    VideoError,
    _video_info,
    probe_audio_streams,
)


@dataclass(frozen=True)
class SilenceSegment:
    """静音区间，时间单位为源视频中的秒。"""

    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_DURATION = re.compile(r"silence_duration:\s*(\d+(?:\.\d+)?)")


def _keep_segments(
    values: Sequence[object], duration: float
) -> list[tuple[float, float]]:
    if not values:
        raise VideoError("请至少保留一个有效的视频片段。")
    result: list[tuple[float, float]] = []
    previous_end = 0.0
    for value in values:
        try:
            if isinstance(value, Mapping):
                start, end = value["start"], value["end"]
            elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                start, end = value[0], value[1]
            else:
                start, end = value.start, value.end
            start, end = float(start), float(end)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError) as error:
            raise VideoError("保留片段必须包含有效的开始和结束时间。") from error
        if (
            not math.isfinite(start)
            or not math.isfinite(end)
            or start < 0
            or end <= start
            or end > duration
        ):
            raise VideoError(f"保留片段必须位于 0 到 {duration:.3f} 秒内，且结束时间大于开始时间。")
        if result and start < previous_end:
            raise VideoError("保留片段必须按时间升序排列，且不能互相重叠。")
        result.append((start, end))
        previous_end = end
    return result


def export_kept_segments(
    source: str | PathLike[str],
    output: str | PathLike[str],
    keep_segments: Sequence[object],
) -> Path:
    """拼接保留的视频时间段，导出为包含全部音轨的 H.264/AAC MP4。"""

    from ..video.render import _binary

    video = Path(source).expanduser()
    duration, _ = _video_info(video)
    try:
        audio_streams = probe_audio_streams(video)
    except AudioDuckingError as error:
        raise VideoError(str(error)) from error
    audio_track_count = len(audio_streams)
    segments = _keep_segments(keep_segments, duration)
    target = Path(output).expanduser()
    if target.resolve() == video.resolve() or (
        target.exists() and os.path.samefile(video, target)
    ):
        raise VideoError("成片输出路径不能与输入视频相同，以免覆盖源文件。")
    if target.suffix.lower() != ".mp4":
        raise VideoError("静音剪辑成片请使用 .mp4 输出路径。")

    graph: list[str] = []
    inputs: list[str] = []
    for index, (start, end) in enumerate(segments):
        graph.append(
            f"[0:v:0]trim=start={start:.6f}:end={end:.6f},setpts=PTS-STARTPTS[v{index}]"
        )
        inputs.append(f"[v{index}]")
        for audio_index in range(audio_track_count):
            label = f"a{index}_{audio_index}"
            graph.append(
                f"[0:a:{audio_index}]atrim=start={start:.6f}:end={end:.6f},"
                f"asetpts=PTS-STARTPTS[{label}]"
            )
            inputs.append(f"[{label}]")
    audio_outputs = "".join(f"[outa{index}]" for index in range(audio_track_count))
    graph.append(
        "".join(inputs)
        + f"concat=n={len(segments)}:v=1:a={audio_track_count}[outv]{audio_outputs}"
    )

    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=".mp4", dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        command = [
            _binary("ffmpeg"), "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-i", str(video.resolve()), "-filter_complex", ";".join(graph),
            "-map", "[outv]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-pix_fmt", "yuv420p",
        ]
        for index in range(audio_track_count):
            command.extend([
                "-map", f"[outa{index}]", f"-map_metadata:s:a:{index}", f"0:s:a:{index}"
            ])
        command.extend(
            ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(temporary)]
        )
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise VideoError(f"视频导出失败：{result.stderr.strip() or 'FFmpeg 执行失败'}")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise VideoError("FFmpeg 未生成有效的视频文件。")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _ffmpeg() -> str:
    executable = shutil.which("ffmpeg")
    if executable is None:
        raise VideoError(missing_ffmpeg_message("ffmpeg"))
    return executable


def _parameters(noise_db: float, min_duration: float) -> tuple[float, float]:
    try:
        threshold, minimum = float(noise_db), float(min_duration)
    except (TypeError, ValueError) as error:
        raise VideoError("静音阈值和最短时长必须是有效数字。") from error
    if not math.isfinite(threshold) or not -100 <= threshold <= 0:
        raise VideoError("静音阈值必须在 -100 到 0 dB 之间。")
    if not math.isfinite(minimum) or minimum <= 0:
        raise VideoError("最短静音时长必须大于 0 秒。")
    return threshold, minimum


def _segments(log: str, duration: float) -> list[SilenceSegment]:
    result: list[SilenceSegment] = []
    start: float | None = None
    for line in log.splitlines():
        found_start = _START.search(line)
        if found_start:
            start = max(0.0, float(found_start.group(1)))
        found_end = _END.search(line)
        if found_end:
            end = min(duration, float(found_end.group(1)))
            if start is None:
                found_length = _SILENCE_DURATION.search(line)
                if found_length:
                    start = end - float(found_length.group(1))
            if start is not None and end > start:
                result.append(SilenceSegment(start, end))
            start = None

    # silencedetect 在文件末尾只报告 silence_start，不会生成 silence_end。
    if start is not None and duration > start:
        result.append(SilenceSegment(start, duration))
    return result


def detect_silence(
    video: str | PathLike[str],
    *,
    noise_db: float = -35.0,
    min_duration: float = 1.0,
) -> list[SilenceSegment]:
    """分析第一个音轨并返回达到阈值与最短时长的静音区间。

    ``noise_db`` 是 FFmpeg silencedetect 的音量阈值（分贝），低于阈值的
    连续音频会被视为静音。检测基于真实音轨，不会解码或修改源文件。
    """

    threshold, minimum = _parameters(noise_db, min_duration)
    source = Path(video).expanduser()
    if not source.is_file():
        raise VideoError(f"视频文件不存在：{source}")
    try:
        audio_length = audio_duration(source)
    except AudioExportError as error:
        raise VideoError(str(error)) from error
    video_length, _ = _video_info(source)
    duration = min(audio_length, video_length)

    result = subprocess.run(
        [
            _ffmpeg(), "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
            "-i", str(source.resolve()), "-map", "0:a:0",
            "-af", f"silencedetect=noise={threshold:g}dB:d={minimum:.6f}",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise VideoError(f"静音检测失败：{result.stderr.strip() or 'FFmpeg 执行失败'}")
    return _segments(result.stderr, duration)
