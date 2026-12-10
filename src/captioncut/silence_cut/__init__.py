"""静音检测的向后兼容导入路径。"""

from ..silence_trimmer import SilenceSegment, detect_silence, export_kept_segments

__all__ = ["SilenceSegment", "detect_silence", "export_kept_segments"]
