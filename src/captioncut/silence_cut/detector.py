"""旧版静音检测导入路径，实际实现位于 :mod:`silence_trimmer`。"""

from ..silence_trimmer.detector import (
    SilenceSegment,
    detect_silence,
    export_kept_segments,
)

__all__ = ["SilenceSegment", "detect_silence", "export_kept_segments"]
