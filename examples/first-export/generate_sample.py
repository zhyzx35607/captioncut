"""从源码仓库调用安装包共用的首次导出样片生成器。"""

from __future__ import annotations

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from captioncut.first_export import main


if __name__ == "__main__":
    raise SystemExit(main(default_output=Path(__file__).with_name("sample.mp4")))
