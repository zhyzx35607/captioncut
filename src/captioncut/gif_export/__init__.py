"""使用 FFmpeg 将本地视频片段导出为 GIF。"""

from .exporter import GIFExportError, export_gif

__all__ = ["GIFExportError", "export_gif"]
