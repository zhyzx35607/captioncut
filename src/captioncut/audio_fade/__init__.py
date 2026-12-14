"""为视频片段的音轨添加淡入淡出，并生成可试听音频。"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .._ffmpeg import missing_ffmpeg_message


class AudioFadeError(ValueError):
    """音频淡入淡出参数或 FFmpeg 操作错误。"""


def audio_fade_filter(duration: float, fade_in: float = 0, fade_out: float = 0) -> str | None:
    """返回按片段本地时间轴应用的 FFmpeg 音轨渐变滤镜。"""

    values = (duration, fade_in, fade_out)
    if any(not math.isfinite(value) for value in values):
        raise AudioFadeError("片段和淡入淡出时长必须是有限数值。")
    if duration <= 0 or fade_in < 0 or fade_out < 0:
        raise AudioFadeError("淡入淡出时长不能小于 0 秒。")
    if fade_in + fade_out > duration + 0.001:
        raise AudioFadeError("淡入和淡出时长之和不能超过片段时长。")
    filters = []
    if fade_in:
        filters.append(f"afade=t=in:st=0:d={fade_in:.3f}")
    if fade_out:
        filters.append(f"afade=t=out:st={duration - fade_out:.3f}:d={fade_out:.3f}")
    return ",".join(filters) or None


def _binary(name: str) -> str:
    binary = shutil.which(name)
    if binary is None:
        raise AudioFadeError(missing_ffmpeg_message(name))
    return binary


def _duration(video: Path) -> float:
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
        raise AudioFadeError("无法读取视频时长。") from error
    if result.returncode != 0 or not math.isfinite(duration) or duration <= 0:
        raise AudioFadeError(f"无法读取视频时长：{result.stderr.strip() or 'ffprobe 执行失败'}")
    return duration


def render_audio_preview(
    video: str | os.PathLike[str],
    output: str | os.PathLike[str],
    start: float | None = None,
    end: float | None = None,
    fade_in: float = 0,
    fade_out: float = 0,
) -> Path:
    """生成当前视频片段的 AAC 试听文件，输入素材保持不变。"""

    source = Path(video)
    target = Path(output)
    if not source.is_file():
        raise AudioFadeError(f"视频文件不存在：{source}")
    if target.resolve() == source.resolve() or (
        target.exists() and os.path.samefile(source, target)
    ):
        raise AudioFadeError("试听文件路径不能与输入视频相同。")
    duration = _duration(source)
    clip_start = 0.0 if start is None else start
    clip_end = duration if end is None else end
    if not math.isfinite(clip_start) or clip_start < 0:
        raise AudioFadeError("裁剪起点必须是大于或等于 0 的有效秒数。")
    if not math.isfinite(clip_end) or clip_end <= clip_start or clip_end > duration + 0.001:
        raise AudioFadeError(f"裁剪终点必须大于起点且不超过视频时长 {duration:.3f} 秒。")
    clip_duration = clip_end - clip_start
    audio_filter = audio_fade_filter(clip_duration, fade_in, fade_out)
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
    command.extend(["-i", str(source.resolve()), "-t", f"{clip_duration:.3f}", "-map", "0:a:0"])
    if audio_filter:
        command.extend(["-af", audio_filter])
    command.extend(["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(temporary_output)])
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode != 0:
            raise AudioFadeError(f"生成试听失败：{result.stderr.strip()}")
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise AudioFadeError("FFmpeg 没有生成有效的试听音频。")
        os.replace(temporary_output, target)
    finally:
        temporary_output.unlink(missing_ok=True)
    return target


__all__ = ["AudioFadeError", "audio_fade_filter", "render_audio_preview"]
