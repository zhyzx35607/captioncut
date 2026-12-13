#!/usr/bin/env python3
"""Run a real video export through CaptionCut and verify the output decodes."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="通过 CaptionCut 命令行烧录字幕、导出真实视频并验证可播放性。"
    )
    parser.add_argument("--input", required=True, metavar="VIDEO", help="输入视频路径")
    parser.add_argument("--output", required=True, metavar="VIDEO", help="输出视频路径")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    source = Path(args.input).expanduser()
    output = Path(args.output).expanduser().resolve()

    try:
        if not source.is_file():
            raise RuntimeError(f"找不到输入视频：{source}")
        if source.resolve() == output:
            raise RuntimeError("输出路径不能与输入视频相同。")

        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if ffmpeg is None or ffprobe is None:
            raise RuntimeError("请先安装 FFmpeg，并确认 ffmpeg 与 ffprobe 已加入 PATH。")

        input_metadata = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(source),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        input_duration = float(json.loads(input_metadata.stdout)["format"]["duration"])
        if input_duration <= 0:
            raise RuntimeError("输入视频时长必须大于 0 秒。")

        output.parent.mkdir(parents=True, exist_ok=True)
        cue_start = input_duration * 0.2
        cue_end = input_duration * 0.8
        with tempfile.TemporaryDirectory(prefix="captioncut-smoke-", dir=output.parent) as temporary:
            subtitles = Path(temporary) / "smoke.srt"
            subtitles_output = Path(temporary) / "smoke-exported.srt"
            subtitles.write_text(
                "1\n"
                f"{_srt_timestamp(cue_start)} --> {_srt_timestamp(cue_end)}\n"
                "CaptionCut 真实字幕导出验证\n",
                encoding="utf-8",
            )
            command = [
                sys.executable,
                "-m",
                "captioncut",
                "render",
                str(source.resolve()),
                "--subtitles",
                str(subtitles),
                "--output",
                str(output),
                "--srt-output",
                str(subtitles_output),
                "--font-size",
                "24",
            ]
            rendered = subprocess.run(
                command,
                cwd=Path(__file__).resolve().parents[1],
                check=False,
                capture_output=True,
                text=True,
            )
            if rendered.returncode != 0:
                detail = rendered.stderr.strip() or rendered.stdout.strip() or "CaptionCut CLI 导出失败。"
                raise RuntimeError(detail)
            if "CaptionCut 真实字幕导出验证" not in subtitles_output.read_text(encoding="utf-8"):
                raise RuntimeError("CaptionCut CLI 未将输入字幕处理并导出到 SRT。")

        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("视频导出没有生成非空输出文件。")

        metadata_result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type:format=duration",
                "-of",
                "json",
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        metadata = json.loads(metadata_result.stdout)
        streams = metadata.get("streams", [])
        if not any(stream.get("codec_type") == "video" for stream in streams):
            raise RuntimeError("导出文件不包含视频流。")
        duration = float(metadata["format"]["duration"])
        if abs(duration - input_duration) > 0.5:
            raise RuntimeError(
                f"导出时长与输入不符：输入 {input_duration:.3f} 秒，输出 {duration:.3f} 秒。"
            )
        decoded = subprocess.run(
            [ffmpeg, "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
            check=False,
            capture_output=True,
            text=True,
        )
        if decoded.returncode != 0:
            detail = decoded.stderr.strip() or "FFmpeg 解码失败。"
            raise RuntimeError(detail)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"媒体导出冒烟测试失败：{error}", file=sys.stderr)
        return 1

    print(
        f"真实媒体冒烟测试通过：CaptionCut CLI 已处理字幕并导出 {output} "
        f"（{duration:.3f} 秒，视频流存在且 FFmpeg 完整解码）"
    )
    return 0


def _srt_timestamp(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{milliseconds:03d}"


if __name__ == "__main__":
    raise SystemExit(main())
