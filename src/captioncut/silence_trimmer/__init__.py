"""基于真实音轨的静音检测与剪辑。"""

from .detector import SilenceSegment, detect_silence, export_kept_segments

__all__ = ["SilenceSegment", "detect_silence", "export_kept_segments"]
