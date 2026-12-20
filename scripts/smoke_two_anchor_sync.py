#!/usr/bin/env python3
"""运行双锚点校正的正式 CLI 与网页端到端冒烟。"""

from __future__ import annotations

import runpy
from pathlib import Path


if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).with_name("smoke_subtitle_two_anchor_sync.py")),
        run_name="__main__",
    )
