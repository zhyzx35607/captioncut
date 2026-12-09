"""竖屏短视频取景接口，复用固定比例裁切与 FFmpeg 导出流程。"""

from __future__ import annotations

from ..aspect_crop import (
    CropGeometry,
    VideoInfo,
    calculate_crop,
    export_crop,
    probe_video,
)

ASPECT_RATIOS = ("9:16", "4:5", "3:4")

# 竖屏工作流沿用已有导出签名，保留时间范围、字幕与样式等能力。
export_reframe = export_crop

__all__ = [
    "ASPECT_RATIOS",
    "CropGeometry",
    "VideoInfo",
    "calculate_crop",
    "export_crop",
    "export_reframe",
    "probe_video",
]
