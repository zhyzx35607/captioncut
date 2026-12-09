"""竖屏短视频取景接口，复用固定比例裁切与 FFmpeg 导出流程。"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from ..aspect_crop import (
    CropGeometry,
    VideoInfo,
    calculate_crop,
    export_crop,
    probe_video,
)
from ..video.render import VideoError

ASPECT_RATIOS = ("9:16", "4:5", "3:4")


def _validate_vertical_ratio(aspect_ratio: str) -> None:
    if aspect_ratio not in ASPECT_RATIOS:
        choices = "、".join(ASPECT_RATIOS)
        raise VideoError(f"竖屏比例请选择 {choices}。")


def calculate_reframe(
    width: int,
    height: int,
    aspect_ratio: str,
    horizontal: float = 50,
    vertical: float = 50,
) -> CropGeometry:
    """计算竖屏裁切区域，位置百分比用于在源画面中调整取景。"""

    _validate_vertical_ratio(aspect_ratio)
    return calculate_crop(width, height, aspect_ratio, horizontal, vertical)


def export_reframe(
    video: str | os.PathLike[str],
    output: str | os.PathLike[str],
    aspect_ratio: str,
    *,
    horizontal: float = 50,
    vertical: float = 50,
    subtitles: Iterable[object] | None = None,
    start: float | None = None,
    end: float | None = None,
    font_size: int = 40,
    position: int | str = 8,
    burn_subtitles: bool = True,
    crf: int = 18,
    style: Mapping[str, object] | None = None,
) -> Path:
    """将预览取景设置导出为新视频，原始视频保持不变。"""

    _validate_vertical_ratio(aspect_ratio)
    return export_crop(
        video,
        output,
        aspect_ratio,
        horizontal=horizontal,
        vertical=vertical,
        subtitles=subtitles,
        start=start,
        end=end,
        font_size=font_size,
        position=position,
        burn_subtitles=burn_subtitles,
        crf=crf,
        style=style,
    )


__all__ = [
    "ASPECT_RATIOS",
    "CropGeometry",
    "VideoInfo",
    "calculate_crop",
    "calculate_reframe",
    "export_crop",
    "export_reframe",
    "probe_video",
]
