"""固定比例视频取景与裁切导出。"""

from __future__ import annotations

import math
import os
import subprocess
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import NamedTuple

from ..subtitle_styles import normalize_style
from ..video.render import (
    VideoError,
    _ass_contents,
    _binary,
    _filter_path,
    _styled_ass_contents,
    _video_info,
    _VideoSize,
)


class VideoInfo(NamedTuple):
    """源视频的总时长与画面尺寸。"""

    width: int
    height: int
    duration: float


class CropGeometry(NamedTuple):
    """源画面中的裁切矩形，坐标从左上角开始。"""

    x: int
    y: int
    width: int
    height: int


_ASPECTS = {
    "9:16": (9, 16),
    "4:5": (4, 5),
    "3:4": (3, 4),
    "1:1": (1, 1),
    "16:9": (16, 9),
}


def probe_video(video: str | os.PathLike[str]) -> VideoInfo:
    """读取视频时长和画面尺寸。"""

    duration, size = _video_info(video)
    return VideoInfo(size.width, size.height, duration)


def _percentage(value: float, label: str) -> float:
    try:
        percentage = float(value)
    except (TypeError, ValueError) as error:
        raise VideoError(f"{label}必须是 0 到 100 之间的数字。") from error
    if not math.isfinite(percentage) or not 0 <= percentage <= 100:
        raise VideoError(f"{label}必须是 0 到 100 之间的数字。")
    return percentage


def _aspect(aspect_ratio: str) -> tuple[int, int]:
    try:
        return _ASPECTS[aspect_ratio]
    except (KeyError, TypeError) as error:
        raise VideoError("画面比例请选择 9:16、4:5、3:4、1:1 或 16:9。") from error


def calculate_crop(
    width: int,
    height: int,
    aspect_ratio: str,
    horizontal: float = 50,
    vertical: float = 50,
) -> CropGeometry:
    """按指定比例计算最大居中取景区域，并应用水平、垂直位置百分比。"""

    if not isinstance(width, int) or not isinstance(height, int) or width < 2 or height < 2:
        raise VideoError("视频画面尺寸必须至少为 2×2 像素。")
    numerator, denominator = _aspect(aspect_ratio)
    horizontal = _percentage(horizontal, "水平位置")
    vertical = _percentage(vertical, "垂直位置")

    # 以约分后的比例倍数取整，确保裁切边长都是偶数且输出画面严格符合比例。
    step = math.lcm(2 // math.gcd(numerator, 2), 2 // math.gcd(denominator, 2))
    scale = min(width // numerator, height // denominator)
    scale -= scale % step
    if scale == 0:
        raise VideoError("视频画面过小，无法生成该比例的有效裁切区域。")

    crop_width = numerator * scale
    crop_height = denominator * scale
    horizontal_space = width - crop_width
    vertical_space = height - crop_height
    x = round(horizontal_space * horizontal / 100)
    y = round(vertical_space * vertical / 100)
    x -= x % 2
    y -= y % 2
    return CropGeometry(x, y, crop_width, crop_height)


def _validate_time_range(
    duration: float, start: float | None, end: float | None
) -> tuple[float, float]:
    try:
        clip_start = 0.0 if start is None else float(start)
        clip_end = duration if end is None else float(end)
    except (TypeError, ValueError) as error:
        raise VideoError("裁剪时间必须是数字。") from error
    if not math.isfinite(clip_start) or clip_start < 0:
        raise VideoError("裁剪起点必须是大于或等于 0 的有效秒数。")
    if not math.isfinite(clip_end) or clip_end <= clip_start or clip_end > duration + 0.001:
        raise VideoError(f"裁剪终点必须大于起点且不超过视频时长 {duration:.3f} 秒。")
    return clip_start, clip_end


def export_crop(
    video: str | os.PathLike[str],
    output: str | os.PathLike[str],
    aspect_ratio: str,
    *,
    horizontal: float = 50,
    vertical: float = 50,
    subtitles: Iterable[object] | None = None,
    start: float | None = None,
    end: float | None = None,
    font_size: int = 40,
    position: int | str = 8,
    burn_subtitles: bool = True,
    crf: int = 18,
    style: Mapping[str, object] | None = None,
) -> Path:
    """裁切视频并可在最终画布上烧录字幕，保留所选时间范围内的音轨。"""

    source = Path(video)
    target = Path(output)
    duration, source_size = _video_info(source)
    if target.resolve() == source.resolve() or (
        target.exists() and os.path.samefile(source, target)
    ):
        raise VideoError("成片输出路径不能与输入视频相同，以免覆盖源文件。")
    clip_start, clip_end = _validate_time_range(duration, start, end)
    geometry = calculate_crop(
        source_size.width, source_size.height, aspect_ratio, horizontal, vertical
    )
    if not isinstance(font_size, int) or not 8 <= font_size <= 200:
        raise VideoError("字号必须是 8 到 200 之间的整数。")
    if isinstance(position, str):
        if position not in {"bottom", "center", "top"}:
            raise VideoError("字幕位置必须是百分比数值或 bottom、center、top。")
    elif not isinstance(position, int) or not 0 <= position <= 100:
        raise VideoError("字幕垂直位置必须是 0 到 100 之间的整数。")
    if not isinstance(crf, int) or not 0 <= crf <= 51:
        raise VideoError("CRF 必须是 0 到 51 之间的整数。")
    normalized_style = None
    if style is not None:
        try:
            normalized_style = normalize_style(style)
        except ValueError as error:
            raise VideoError(str(error)) from error

    target.parent.mkdir(parents=True, exist_ok=True)
    command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
    if clip_start:
        command.extend(["-ss", f"{clip_start:.3f}"])
    command.extend(
        [
            "-i",
            str(source.resolve()),
            "-t",
            f"{clip_end - clip_start:.3f}",
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
        ]
    )
    crop_filter = (
        f"crop={geometry.width}:{geometry.height}:{geometry.x}:{geometry.y}"
    )
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=target.suffix or ".mp4", dir=target.parent
    )
    os.close(descriptor)
    temporary_output = Path(temporary_name)
    try:
        if burn_subtitles:
            subtitle_items = () if subtitles is None else subtitles
            output_size = _VideoSize(geometry.width, geometry.height)
            ass = (
                _ass_contents(subtitle_items, clip_start, clip_end, output_size, font_size, position)
                if normalized_style is None
                else _styled_ass_contents(subtitle_items, clip_start, clip_end, output_size, normalized_style)
            )
            with tempfile.TemporaryDirectory(prefix="captioncut-") as temporary_dir:
                ass_path = Path(temporary_dir) / "captions.ass"
                ass_path.write_text(ass, encoding="utf-8")
                command.extend(
                    [
                        "-vf",
                        f"{crop_filter},ass='{_filter_path(ass_path)}'",
                        "-c:v",
                        "libx264",
                        "-crf",
                        str(crf),
                        "-preset",
                        "medium",
                    ]
                )
                command.extend(
                    ["-c:a", "aac", "-movflags", "+faststart", str(temporary_output)]
                )
                result = subprocess.run(command, check=False, capture_output=True, text=True)
        else:
            command.extend(
                [
                    "-vf",
                    crop_filter,
                    "-c:v",
                    "libx264",
                    "-crf",
                    str(crf),
                    "-preset",
                    "veryfast",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    str(temporary_output),
                ]
            )
            result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode != 0:
            raise VideoError(f"FFmpeg 导出失败：{result.stderr.strip()}")
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise VideoError("FFmpeg 没有生成有效的视频文件。")
        os.replace(temporary_output, target)
    finally:
        temporary_output.unlink(missing_ok=True)
    return target
