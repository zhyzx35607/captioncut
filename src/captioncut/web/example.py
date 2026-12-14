"""无需下载素材的本地首次导出示例。"""

from __future__ import annotations

import tempfile
from pathlib import Path

from ..first_export import SAMPLE_SUBTITLES, generate_sample
from ..subtitles import SubtitleCue, parse_srt
from ..video.render import ffprobe_duration

EXAMPLE_VIDEO_NAME = "captioncut-example.mp4"
EXAMPLE_PROJECT_NAME = "首次导出体验"


def example_cues() -> list[SubtitleCue]:
    """提供可直接编辑、预览与导出的简体中文字幕。"""
    return parse_srt(SAMPLE_SUBTITLES)


def generate_example(output: Path) -> None:
    """原子写入 8 秒 H.264/AAC 视频，不使用网络或额外素材。"""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".captioncut-example-", dir=output.parent) as directory:
        temporary = Path(directory) / output.name
        generate_sample(temporary, temporary.with_suffix(".srt"))
        ffprobe_duration(temporary)
        temporary.replace(output)
