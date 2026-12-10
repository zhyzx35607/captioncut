"""短视频画幅计算与真实 FFmpeg 取景导出。"""

from __future__ import annotations

import math
import os
import subprocess
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path

from ..aspect_crop import CropGeometry, VideoInfo, export_crop, probe_video
from ..subtitle_styles import normalize_style
from ..video.render import (
    VideoError,
    _VideoSize,
    _ass_contents,
    _binary,
    _filter_path,
    _styled_ass_contents,
    _video_info,
)

ASPECT_RATIOS = ("9:16", "1:1", "original")
_RATIO_VALUES = {"9:16": (9, 16), "1:1": (1, 1)}
_MODES = {"crop", "blur"}


def _percentage(value: float, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise VideoError(f"{name}必须是 0 到 100 之间的数字。") from error
    if not math.isfinite(result) or not 0 <= result <= 100:
        raise VideoError(f"{name}必须是 0 到 100 之间的数字。")
    return result


def _geometry(width: int, height: int, aspect_ratio: str) -> CropGeometry:
    if not isinstance(width, int) or not isinstance(height, int) or width < 2 or height < 2:
        raise VideoError("视频画面尺寸必须至少为 2×2 像素。")
    if aspect_ratio == "original":
        return CropGeometry(0, 0, width, height)

    try:
        numerator, denominator = _RATIO_VALUES[aspect_ratio]
    except (KeyError, TypeError) as error:
        raise VideoError("画面比例请选择 9:16、1:1 或保留原比例。") from error
    # 取能够放进原画面的最大精确比例矩形，同时保证尺寸为偶数。
    step = math.lcm(2 // math.gcd(numerator, 2), 2 // math.gcd(denominator, 2))
    scale = min(width // numerator, height // denominator)
    scale -= scale % step
    if scale == 0:
        raise VideoError("视频画面过小，无法生成该比例的有效输出画面。")
    crop_width, crop_height = numerator * scale, denominator * scale
    return CropGeometry(0, 0, crop_width, crop_height)


def calculate_reframe(
    width: int,
    height: int,
    aspect_ratio: str,
    horizontal: float = 50,
    vertical: float = 50,
) -> CropGeometry:
    """计算目标画布和源画面中的固定裁切框。位置百分比从左上角向右下角增加。"""

    geometry = _geometry(width, height, aspect_ratio)
    horizontal = _percentage(horizontal, "水平位置")
    vertical = _percentage(vertical, "垂直位置")
    x_space, y_space = width - geometry.width, height - geometry.height
    x = round(x_space * horizontal / 100)
    y = round(y_space * vertical / 100)
    # 保持 4:2:0 编码兼容，并与预览端的偶数像素定位一致。
    x -= x % 2
    y -= y % 2
    return CropGeometry(x, y, geometry.width, geometry.height)


def _time_range(duration: float, start: float | None, end: float | None) -> tuple[float, float]:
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


def _filter_graph(
    mode: str,
    geometry: CropGeometry,
    subtitles_path: Path | None,
) -> str:
    width, height = geometry.width, geometry.height
    if mode == "blur":
        # 背景放大覆盖目标画布后模糊；前景等比缩小并完整保留。
        # 4:2:0 色度平面的尺寸只有画面的一半，低分辨率输出需限制模糊半径。
        blur_radius = min(24, max(1, min(width, height) // 4))
        graph = (
            "[0:v]split=2[background][foreground];"
            f"[background]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur={blur_radius}:2[blurred];"
            f"[foreground]scale={width}:{height}:force_original_aspect_ratio=decrease[full];"
            "[blurred][full]overlay=(W-w)/2:(H-h)/2:format=auto,setsar=1[framed]"
        )
    else:
        graph = f"[0:v]crop={width}:{height}:{geometry.x}:{geometry.y},setsar=1[framed]"
    if subtitles_path is not None:
        graph += f";[framed]ass='{_filter_path(subtitles_path)}'[outv]"
    else:
        graph += ";[framed]null[outv]"
    return graph


def export_reframe(
    video: str | os.PathLike[str],
    output: str | os.PathLike[str],
    aspect_ratio: str,
    *,
    horizontal: float = 50,
    vertical: float = 50,
    mode: str = "crop",
    subtitles: Iterable[object] | None = None,
    start: float | None = None,
    end: float | None = None,
    font_size: int = 40,
    position: int | str = 8,
    burn_subtitles: bool = True,
    crf: int = 18,
    style: Mapping[str, object] | None = None,
) -> Path:
    """按取景位置裁切，或以模糊背景衬托完整画面后导出成片。"""

    if not isinstance(mode, str) or mode not in _MODES:
        raise VideoError("取景方式请选择裁切或完整画面加模糊背景。")
    source = Path(video).expanduser()
    target = Path(output).expanduser()
    duration, source_size = _video_info(source)
    if target.resolve() == source.resolve() or (target.exists() and os.path.samefile(source, target)):
        raise VideoError("成片输出路径不能与输入视频相同，以免覆盖源文件。")
    clip_start, clip_end = _time_range(duration, start, end)
    geometry = calculate_reframe(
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
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=target.suffix or ".mp4", dir=target.parent
    )
    os.close(descriptor)
    temporary_output = Path(temporary_name)
    try:
        ass_context = (
            tempfile.TemporaryDirectory(prefix=".captioncut-", dir=target.parent)
            if burn_subtitles
            else None
        )
        try:
            ass_path = None
            if ass_context is not None:
                ass_path = Path(ass_context.name) / "captions.ass"
                output_size = _VideoSize(geometry.width, geometry.height)
                cue_items = () if subtitles is None else subtitles
                contents = (
                    _ass_contents(cue_items, clip_start, clip_end, output_size, font_size, position)
                    if normalized_style is None
                    else _styled_ass_contents(cue_items, clip_start, clip_end, output_size, normalized_style)
                )
                ass_path.write_text(contents, encoding="utf-8")
            graph = _filter_graph(mode, geometry, ass_path)
            command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
            if clip_start:
                command.extend(["-ss", f"{clip_start:.3f}"])
            command.extend(
                [
                    "-i", str(source.resolve()),
                    "-t", f"{clip_end - clip_start:.3f}",
                    "-filter_complex", graph,
                    "-map", "[outv]",
                    "-map", "0:a?",
                    "-c:v", "libx264",
                    "-pix_fmt",
                    "yuv420p" if geometry.width % 2 == 0 and geometry.height % 2 == 0 else "yuv444p",
                    "-crf", str(crf),
                    "-preset", "medium" if burn_subtitles else "veryfast",
                    "-c:a", "aac",
                    "-movflags", "+faststart",
                    str(temporary_output),
                ]
            )
            result = subprocess.run(command, check=False, capture_output=True, text=True)
        finally:
            if ass_context is not None:
                ass_context.cleanup()
        if result.returncode != 0:
            raise VideoError(f"FFmpeg 导出失败：{result.stderr.strip()}")
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise VideoError("FFmpeg 没有生成有效的视频文件。")
        os.replace(temporary_output, target)
    finally:
        temporary_output.unlink(missing_ok=True)
    return target


__all__ = [
    "ASPECT_RATIOS",
    "CropGeometry",
    "VideoInfo",
    "calculate_reframe",
    "export_crop",
    "export_reframe",
    "probe_video",
]
