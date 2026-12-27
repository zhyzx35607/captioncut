#!/usr/bin/env python3
"""在独立空缓存环境中实跑安装、字幕与视频导出验收。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    result = subprocess.run(
        ["bash", str(PROJECT_ROOT / "scripts" / "smoke_ci_export_recovery.sh")],
        cwd=PROJECT_ROOT,
        check=False,
    )
    return result.returncode if result.returncode >= 0 else 128 - result.returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except OSError as error:
        print(f"CaptionCut 安装与导出实跑失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
