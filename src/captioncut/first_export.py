"""为首次导出体验生成不依赖下载素材的本地样片。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ._ffmpeg import missing_ffmpeg_message
from .video.render import VideoError


DURATION = 8.0
WIDTH = 960
HEIGHT = 540
FRAME_RATE = 24
SAMPLE_SUBTITLES = """1
00:00:00,400 --> 00:00:02,200
准备好了吗？今天用一个小样片完成首次导出。

2
00:00:02,300 --> 00:00:04,300
字幕会跟着时间轴，保持清晰易读。

3
00:00:04,500 --> 00:00:06,500
选择合适的片段，导出带字幕的视频。

4
00:00:06,700 --> 00:00:07,800
这是一个完全本地生成的示例。
"""


def _video_command(ffmpeg: str, output: Path) -> list[str]:
    filters = (
        "drawbox=x=90:y=100:w=180:h=180:color=0xf2b84b:t=fill,"
        "drawbox=x=590:y=285:w=250:h=115:color=0x2eb5a6:t=fill,"
        "drawbox=x=425:y=170:w=56:h=56:color=0xec6b5f:t=fill,"
        "drawbox=x=0:y=0:w=960:h=8:color=0xf2b84b:t=fill,"
        "drawbox=x=0:y=532:w=960:h=8:color=0x2eb5a6:t=fill,"
        "hue=H=2*PI*t/8"
    )
    return [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x14273b:s={WIDTH}x{HEIGHT}:r={FRAME_RATE}:d={DURATION:g}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={DURATION:g}",
        "-vf",
        filters,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "24",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output),
    ]


def generate_sample(
    output: str | Path, subtitles: str | Path | None = None
) -> tuple[Path, Path]:
    """生成 MP4 和 UTF-8 SRT，返回两个输出文件的绝对路径。"""
    output = Path(output).expanduser().resolve()
    subtitles = Path(subtitles).expanduser().resolve() if subtitles else output.with_suffix(".srt")
    if output.suffix.lower() != ".mp4":
        raise VideoError("视频输出路径必须使用 .mp4 扩展名。")
    if subtitles.suffix.lower() != ".srt":
        raise VideoError("字幕输出路径必须使用 .srt 扩展名。")
    if output == subtitles or _same_file(output, subtitles):
        raise VideoError("视频与字幕不能输出到同一个文件。")
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise VideoError(missing_ffmpeg_message("ffmpeg"))

    output.parent.mkdir(parents=True, exist_ok=True)
    subtitles.parent.mkdir(parents=True, exist_ok=True)
    temporary_video: Path | None = None
    temporary_subtitles: Path | None = None
    try:
        temporary_video = _temporary_path(output)
        temporary_subtitles = _temporary_path(subtitles)
        try:
            subprocess.run(
                _video_command(ffmpeg, temporary_video),
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as error:
            detail = error.stderr.strip() or "请检查 FFmpeg 是否支持 libx264 和 AAC 编码。"
            raise VideoError(f"生成示例视频失败：{detail}") from error
        if not temporary_video.is_file() or temporary_video.stat().st_size == 0:
            raise VideoError("FFmpeg 没有生成有效的视频文件。")
        temporary_subtitles.write_text(SAMPLE_SUBTITLES, encoding="utf-8")
        _replace_outputs(
            ((output, temporary_video), (subtitles, temporary_subtitles))
        )
    finally:
        if temporary_video is not None:
            temporary_video.unlink(missing_ok=True)
        if temporary_subtitles is not None:
            temporary_subtitles.unlink(missing_ok=True)
    return output, subtitles


def _same_file(first: Path, second: Path) -> bool:
    """检查两个已存在的路径是否指向同一个文件或目录。"""
    try:
        return os.path.samefile(first, second)
    except (FileNotFoundError, OSError):
        return False


def _temporary_path(target: Path) -> Path:
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}-", suffix=target.suffix, dir=target.parent
    )
    os.close(descriptor)
    return Path(name)


def _backup_path(target: Path) -> Path:
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}-", suffix=".bak", dir=target.parent
    )
    os.close(descriptor)
    backup = Path(name)
    backup.unlink()
    return backup


def _replace_outputs(outputs: tuple[tuple[Path, Path], tuple[Path, Path]]) -> None:
    """提交两个已生成的文件，并在提交失败时恢复旧文件。"""
    backups: list[tuple[Path, Path | None]] = []
    attempted: list[Path] = []
    try:
        for target, _temporary in outputs:
            backup = None
            if os.path.lexists(target):
                backup = _backup_path(target)
                try:
                    target.replace(backup)
                except BaseException:
                    backup.unlink(missing_ok=True)
                    raise
            backups.append((target, backup))
        for target, temporary in outputs:
            attempted.append(target)
            temporary.replace(target)
    except BaseException:
        for target in reversed(attempted):
            target.unlink(missing_ok=True)
        for target, backup in reversed(backups):
            if backup is not None and os.path.lexists(backup):
                backup.replace(target)
        raise
    else:
        for _target, backup in backups:
            if backup is not None:
                backup.unlink(missing_ok=True)


def _probe_summary(ffprobe: str, output: Path) -> str | None:
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,pix_fmt,sample_rate",
            "-show_entries",
            "format=duration,format_name",
            "-of",
            "json",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None

    try:
        metadata = json.loads(result.stdout)
        streams = metadata.get("streams", [])
        video = next(stream for stream in streams if stream.get("codec_type") == "video")
        audio = next(stream for stream in streams if stream.get("codec_type") == "audio")
        duration = float(metadata["format"]["duration"])
    except (KeyError, StopIteration, TypeError, ValueError):
        return None

    return (
        f"格式：{metadata.get('format', {}).get('format_name', 'mp4')}；"
        f"视频：{video.get('codec_name', '?')} {video.get('width', '?')}×{video.get('height', '?')} "
        f"{video.get('pix_fmt', '?')}；音频：{audio.get('codec_name', '?')} "
        f"{audio.get('sample_rate', '?')} Hz；时长：{duration:.3f} 秒"
    )


def main(*, default_output: Path | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="生成无需下载素材的 CaptionCut 首次导出示例视频和中文字幕"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output or Path("sample.mp4"),
        help="输出 MP4 路径（默认：%(default)s）",
    )
    parser.add_argument(
        "--subtitles",
        type=Path,
        help="输出 SRT 路径（默认：与 MP4 同名）",
    )
    args = parser.parse_args()
    try:
        output, subtitles = generate_sample(args.output, args.subtitles)
    except (VideoError, OSError) as error:
        raise SystemExit(str(error)) from error

    print(f"已生成视频：{output}")
    print(f"已生成字幕：{subtitles}")
    ffprobe = shutil.which("ffprobe")
    summary = _probe_summary(ffprobe, output) if ffprobe else None
    print(summary or f"格式：MP4/H.264 + AAC；画面：{WIDTH}×{HEIGHT}；时长：约 {DURATION:.1f} 秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
