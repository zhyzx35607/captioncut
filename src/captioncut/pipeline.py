"""字幕与视频 API 的兼容导入入口。"""

from __future__ import annotations

import os
from pathlib import Path

from .subtitles import (
    SubtitleCue,
    clip_cues,
    read_srt,
    shift_cue_range,
    shift_cues,
    write_srt,
)
from .video import VideoError, export_video, ffprobe_duration

# 保留旧导入名，CLI、网页和新调用统一走视频模块中的真实实现。
PipelineError = VideoError


def run_pipeline(
    video: str | os.PathLike[str],
    output_dir: str | os.PathLike[str],
    model: str = "base",
    language: str | None = None,
    device: str = "cpu",
    start: float | None = None,
    end: float | None = None,
    burn_subtitles: bool = True,
    subtitle_file: str | os.PathLike[str] | None = None,
    skip_transcribe: bool = False,
    allow_placeholder: bool = False,
    font_size: int = 32,
    position: str = "bottom",
    subtitle_offset: float = 0,
) -> dict[str, Path]:
    """使用已有 SRT 导出成片，保留旧版流水线的导入入口。

    首版不包含语音识别，因此必须传入 ``subtitle_file``。旧版模型参数仍保留在
    函数签名中，避免已有调用在导入时失效。
    """

    del model, language, device, skip_transcribe, allow_placeholder
    source = Path(video)
    if subtitle_file is None:
        raise PipelineError("首版不包含语音识别，请先提供 SRT 字幕文件。")
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    subtitle = Path(subtitle_file)
    output = destination / f"{source.stem}_成片.mp4"
    export_video(
        source,
        subtitle if burn_subtitles else None,
        output,
        start=start,
        end=end,
        burn_subtitles=burn_subtitles,
        font_size=font_size,
        position=position,  # type: ignore[arg-type]
        subtitle_offset=subtitle_offset,
    )
    return {"subtitle": subtitle, "video": output}


__all__ = [
    "PipelineError",
    "SubtitleCue",
    "clip_cues",
    "export_video",
    "ffprobe_duration",
    "read_srt",
    "run_pipeline",
    "shift_cue_range",
    "shift_cues",
    "write_srt",
]
