#!/usr/bin/env python3
"""运行正式 CLI 的 SRT 与 WebVTT 双向转换冒烟验证。"""

from pathlib import Path
import runpy


if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).with_name("smoke_subtitle_format_convert.py")),
        run_name="__main__",
    )
