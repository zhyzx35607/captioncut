#!/usr/bin/env python3
"""Run a real video export through CaptionCut and verify the output decodes."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPOSITORY_ROOT / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from captioncut import export_video, ffprobe_duration


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="通过 CaptionCut 的视频导出 API 转码并验证一段视频。"
    )
    parser.add_argument("--input", required=True, metavar="VIDEO", help="输入视频路径")
    parser.add_argument("--output", required=True, metavar="VIDEO", help="输出视频路径")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    source = Path(args.input).expanduser()
    output = Path(args.output).expanduser()

    try:
        export_video(source, None, output, burn_subtitles=False)
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("视频导出没有生成非空输出文件。")

        duration = ffprobe_duration(output)
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise RuntimeError("找不到 ffmpeg，无法验证导出视频能否完整解码。")
        decoded = subprocess.run(
            [ffmpeg, "-v", "error", "-i", str(output), "-f", "null", "-"],
            check=False,
            capture_output=True,
            text=True,
        )
        if decoded.returncode != 0:
            detail = decoded.stderr.strip() or "FFmpeg 解码失败。"
            raise RuntimeError(detail)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"媒体导出冒烟测试失败：{error}", file=sys.stderr)
        return 1

    print(f"媒体导出冒烟测试通过：{output}（{duration:.3f} 秒）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
