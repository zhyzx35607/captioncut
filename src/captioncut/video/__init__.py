"""基于 FFmpeg 的视频裁剪与字幕烧录。"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

from ..subtitles import clip_cues, read_srt, shift_cues, write_srt


class VideoError(ValueError):
    """可直接展示给用户的视频处理错误。"""


SubtitlePosition = Literal["bottom", "center", "top"]
_POSITIONS: dict[str, tuple[int, int]] = {
    "bottom": (2, 36),
    "center": (5, 0),
    "top": (8, 36),
}


def _binary(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise VideoError(f"找不到 {name}，请先安装 FFmpeg 并确保它在 PATH 中。")
    return path


def ffprobe_duration(video: str | os.PathLike[str]) -> float:
    """使用 ffprobe 获取视频总时长。"""

    source = Path(video)
    if not source.is_file():
        raise VideoError(f"视频文件不存在：{source}")
    result = subprocess.run(
        [
            _binary("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise VideoError(f"无法读取视频时长：{result.stderr.strip()}")
    try:
        duration = float(result.stdout.strip())
    except ValueError as error:
        raise VideoError("ffprobe 返回了无效的视频时长。") from error
    if not math.isfinite(duration) or duration < 0:
        raise VideoError("ffprobe 返回了无效的视频时长。")
    return duration


def _subtitle_filter(path: Path, font_size: int, position: SubtitlePosition) -> str:
    # FFmpeg 将相对字幕路径按目标目录解析，避免父目录字符干扰 filter 语法。
    alignment, margin = _POSITIONS[position]
    style = (
        f"FontSize={font_size}\\,Alignment={alignment}\\,MarginV={margin}"
        "\\,Outline=2\\,Shadow=1"
    )
    return f"subtitles='{path.name}':force_style='{style}'"


def _validate_range(start: float | None, end: float | None) -> tuple[float, float | None]:
    clip_start = 0.0 if start is None else float(start)
    clip_end = None if end is None else float(end)
    if not math.isfinite(clip_start) or (clip_end is not None and not math.isfinite(clip_end)):
        raise VideoError("裁剪时间必须是有限数字。")
    if clip_start < 0:
        raise VideoError("裁剪起点不能小于 0。")
    if clip_end is not None and clip_end <= clip_start:
        raise VideoError("裁剪终点必须大于起点。")
    return clip_start, clip_end


def export_video(
    video: str | os.PathLike[str],
    subtitle_file: str | os.PathLike[str] | None,
    output: str | os.PathLike[str],
    start: float | None = None,
    end: float | None = None,
    burn_subtitles: bool = True,
    crf: int = 18,
    font_size: int = 32,
    position: SubtitlePosition = "bottom",
    subtitle_offset: float = 0,
) -> Path:
    """裁剪视频并可选烧录 SRT 字幕，输出 H.264 MP4。

    裁剪与字幕偏移都以输入视频时间轴为基准。输出片段中的字幕会从 0 秒开始，
    片段以外的字幕会被裁掉。成功后才替换已有目标文件。
    """

    source = Path(video)
    target = Path(output)
    if not source.is_file():
        raise VideoError(f"视频文件不存在：{source}")
    if target.resolve() == source.resolve() or (target.exists() and os.path.samefile(source, target)):
        raise VideoError("成片输出路径不能与输入视频相同，以免覆盖源文件。")
    subtitle_path = Path(subtitle_file) if subtitle_file is not None else None
    if subtitle_path is not None and not subtitle_path.is_file():
        raise VideoError(f"字幕文件不存在：{subtitle_path}")

    clip_start, clip_end = _validate_range(start, end)
    try:
        offset = float(subtitle_offset)
    except (TypeError, ValueError) as error:
        raise VideoError("字幕偏移必须是数字。") from error
    if not math.isfinite(offset):
        raise VideoError("字幕偏移必须是有限数字。")
    try:
        size = int(font_size)
    except (TypeError, ValueError) as error:
        raise VideoError("字号必须是整数。") from error
    if size < 8 or size > 200:
        raise VideoError("字号必须在 8 到 200 之间。")
    if position not in _POSITIONS:
        raise VideoError("字幕位置必须是 bottom、center 或 top。")
    if not 0 <= int(crf) <= 51:
        raise VideoError("CRF 必须在 0 到 51 之间。")

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_subtitle: Path | None = None
    temporary_output: Path | None = None
    try:
        subtitle_filter: str | None = None
        if burn_subtitles and subtitle_path is not None:
            cues = read_srt(subtitle_path)
            if offset:
                cues = shift_cues(cues, offset)
            if clip_start or clip_end is not None:
                cues = clip_cues(cues, clip_start, clip_end)
            if cues:
                descriptor, name = tempfile.mkstemp(
                    prefix=".captioncut-字幕-", suffix=".srt", dir=target.parent
                )
                os.close(descriptor)
                temporary_subtitle = Path(name)
                write_srt(cues, temporary_subtitle)
                subtitle_filter = _subtitle_filter(temporary_subtitle, size, position)

        suffix = target.suffix or ".mp4"
        descriptor, name = tempfile.mkstemp(
            prefix=f".{target.stem}.captioncut-", suffix=suffix, dir=target.parent
        )
        os.close(descriptor)
        temporary_output = Path(name)

        command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
        if start is not None:
            command += ["-ss", f"{clip_start:.3f}"]
        command += ["-i", str(source.resolve())]
        if clip_end is not None:
            command += ["-t", f"{clip_end - clip_start:.3f}"]
        if subtitle_filter is not None:
            command += ["-vf", subtitle_filter]
        command += [
            "-c:v",
            "libx264",
            "-crf",
            str(int(crf)),
            "-preset",
            "medium",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(temporary_output.resolve()),
        ]
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            cwd=target.parent.resolve(),
        )
        if result.returncode != 0:
            raise VideoError(f"FFmpeg 导出失败：{result.stderr.strip()}")
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise VideoError("FFmpeg 没有生成有效的视频文件。")
        os.replace(temporary_output, target)
        temporary_output = None
        return target
    finally:
        if temporary_subtitle is not None:
            temporary_subtitle.unlink(missing_ok=True)
        if temporary_output is not None:
            temporary_output.unlink(missing_ok=True)


__all__ = ["SubtitlePosition", "VideoError", "export_video", "ffprobe_duration"]
