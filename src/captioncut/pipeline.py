"""为网页和旧版 Python 调用保留的字幕导出便捷接口。"""

from __future__ import annotations

from os import PathLike
from pathlib import Path

from .subtitles import SubtitleCue, read_srt, write_srt
from .video import VideoError, ffprobe_duration, render_video

PipelineError = VideoError


def export_video(
    video: str | PathLike[str],
    subtitle_file: str | PathLike[str] | None,
    output: str | PathLike[str],
    start: float | None = None,
    end: float | None = None,
    burn_subtitles: bool = True,
    font_size: int = 40,
    position: int = 8,
) -> Path:
    """读取 SRT 并调用统一的视频渲染实现。"""

    cues = read_srt(subtitle_file) if subtitle_file is not None else []
    return render_video(
        video,
        cues,
        output,
        start=start,
        end=end,
        font_size=font_size,
        position=position,
        burn_subtitles=burn_subtitles,
    )


__all__ = [
    "PipelineError",
    "SubtitleCue",
    "export_video",
    "ffprobe_duration",
    "read_srt",
    "write_srt",
]
