"""基于本机 FFmpeg 的视频裁剪与字幕烧录。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from ..subtitles import read_srt, shift_cues
from .render import VideoError, ffprobe_duration, preview_video, render_video

SubtitlePosition = Literal["bottom", "center", "top"]


def export_video(
    video: str | Path,
    subtitle_file: str | Path | None,
    output: str | Path,
    start: float | None = None,
    end: float | None = None,
    burn_subtitles: bool = True,
    crf: int = 18,
    font_size: int = 32,
    position: SubtitlePosition = "bottom",
    subtitle_offset: float = 0,
) -> Path:
    """保留 SRT 路径式的旧入口，并复用 ``render_video`` 完成实际导出。"""

    if not 0 <= int(crf) <= 51:
        raise VideoError("CRF 必须在 0 到 51 之间。")
    try:
        offset = float(subtitle_offset)
    except (TypeError, ValueError) as error:
        raise VideoError("字幕偏移必须是数字。") from error
    if not math.isfinite(offset):
        raise VideoError("字幕偏移必须是有限数字。")
    if position not in {"bottom", "center", "top"}:
        raise VideoError("字幕位置必须是 bottom、center 或 top。")

    cues = []
    if subtitle_file is not None:
        subtitle_path = Path(subtitle_file)
        if not subtitle_path.is_file():
            raise VideoError(f"字幕文件不存在：{subtitle_path}")
        cues = read_srt(subtitle_path)
        if offset:
            cues = shift_cues(cues, offset)

    return render_video(
        video,
        cues,
        output,
        start=start,
        end=end,
        font_size=font_size,
        position=position,
        burn_subtitles=burn_subtitles,
        crf=int(crf),
    )


__all__ = [
    "SubtitlePosition",
    "VideoError",
    "export_video",
    "ffprobe_duration",
    "preview_video",
    "render_video",
]
