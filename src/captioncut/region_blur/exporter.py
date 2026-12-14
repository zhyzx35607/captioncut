"""使用 FFmpeg 对视频中的固定矩形区域进行模糊。"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .._ffmpeg import missing_ffmpeg_message
from ..video.render import VideoError


class RegionBlurError(VideoError):
    """可直接展示给用户的区域模糊错误。"""


@dataclass(frozen=True)
class BlurRegion:
    """以源视频像素坐标和秒为单位的固定矩形模糊区域。"""

    x: int
    y: int
    width: int
    height: int
    start: float
    end: float
    strength: int = 12


@dataclass(frozen=True)
class _VideoInfo:
    duration: float
    width: int
    height: int


def _binary(name: str) -> str:
    executable = shutil.which(name)
    if executable is None:
        raise RegionBlurError(missing_ffmpeg_message(name))
    return executable


def probe_video(video: str | os.PathLike[str]) -> dict[str, float | int]:
    """返回视频的时长、宽和高。"""

    source = Path(video).expanduser()
    if not source.is_file():
        raise RegionBlurError(f"视频文件不存在：{source}")
    result = subprocess.run(
        [
            _binary("ffprobe"), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "format=duration:stream=width,height",
            "-of", "json", str(source),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RegionBlurError(f"无法读取视频信息：{result.stderr.strip() or 'ffprobe 执行失败'}")
    try:
        info = json.loads(result.stdout)
        stream = info["streams"][0]
        duration = float(info["format"]["duration"])
        width, height = int(stream["width"]), int(stream["height"])
    except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise RegionBlurError("ffprobe 未返回有效的视频时长或画面尺寸。") from error
    if not math.isfinite(duration) or duration <= 0 or width <= 0 or height <= 0:
        raise RegionBlurError("视频时长或画面尺寸无效。")
    return {"duration": duration, "width": width, "height": height}


def _as_region(value: BlurRegion | Mapping[str, object] | object) -> BlurRegion:
    try:
        if isinstance(value, Mapping):
            fields = {name: value[name] for name in ("x", "y", "width", "height", "start", "end")}
            fields["strength"] = value.get("strength", 12)
        else:
            fields = {name: getattr(value, name) for name in ("x", "y", "width", "height", "start", "end")}
            fields["strength"] = getattr(value, "strength", 12)
        numeric = {key: float(item) for key, item in fields.items()}
        region = BlurRegion(
            x=round(numeric["x"]), y=round(numeric["y"]),
            width=round(numeric["width"]), height=round(numeric["height"]),
            start=numeric["start"], end=numeric["end"],
            strength=round(numeric["strength"]),
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as error:
        raise RegionBlurError("模糊区域必须包含有效的 x、y、width、height、start 和 end。") from error
    values = (region.x, region.y, region.width, region.height, region.start, region.end, region.strength)
    if not all(math.isfinite(value) for value in values):
        raise RegionBlurError("模糊区域参数必须是有限数值。")
    if region.x < 0 or region.y < 0 or region.width < 2 or region.height < 2:
        raise RegionBlurError("矩形位置不能小于 0，宽和高至少为 2 像素。")
    if region.start < 0 or region.end <= region.start:
        raise RegionBlurError("模糊区域的结束时间必须大于开始时间，且不能早于 0。")
    if not 1 <= region.strength <= 50:
        raise RegionBlurError("模糊强度必须是 1 到 50 之间的整数。")
    return region


def _regions(values: Sequence[BlurRegion | Mapping[str, object] | object], info: _VideoInfo) -> list[BlurRegion]:
    if not values:
        raise RegionBlurError("请至少添加一个模糊区域。")
    if len(values) > 5:
        raise RegionBlurError("最多可添加 5 个模糊区域。")
    result = [_as_region(value) for value in values]
    for region in result:
        if region.x + region.width > info.width or region.y + region.height > info.height:
            raise RegionBlurError("模糊区域超出视频画面范围。")
        if region.end > info.duration + 0.01:
            raise RegionBlurError("模糊区域的结束时间不能超过视频时长。")
    return result


def _filter_graph(regions: Sequence[BlurRegion], *, preview_at: float | None = None) -> str:
    """逐个裁切、模糊并叠回原画；预览只处理当前时刻生效的区域。"""

    active = [region for region in regions if preview_at is None or region.start <= preview_at <= region.end]
    if not active:
        return "[0:v]null[outv]"
    # 在 4:4:4 画布内按原坐标处理，避免色度对齐缩掉奇数位置或边缘像素。
    parts: list[str] = ["[0:v]format=yuv444p[blurinput]"]
    current = "blurinput"
    for index, region in enumerate(active):
        x, y, width, height = region.x, region.y, region.width, region.height
        radius = min(region.strength, width // 2, height // 2)
        parts.extend(
            [
                f"[{current}]split=2[base{index}][roi{index}]",
                f"[roi{index}]crop={width}:{height}:{x}:{y},boxblur=lr={radius}:lp=2:cr={radius}:cp=2[blur{index}]",
            ]
        )
        if preview_at is None:
            enable = f"between(t,{region.start:.6f},{region.end:.6f})"
        else:
            enable = "1"
        output = "outv" if index == len(active) - 1 else f"baseout{index}"
        parts.append(f"[base{index}][blur{index}]overlay={x}:{y}:format=yuv444:enable='{enable}'[{output}]")
        current = output
    return ";".join(parts)


def _run(command: list[str], message: str) -> None:
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RegionBlurError(f"{message}：{result.stderr.strip() or 'FFmpeg 执行失败'}")


def _target(source: Path, output: str | os.PathLike[str], description: str) -> Path:
    target = Path(output).expanduser()
    if target.resolve() == source.resolve() or (target.exists() and os.path.samefile(source, target)):
        raise RegionBlurError(f"{description}路径不能与输入视频相同，以免覆盖源文件。")
    if not target.suffix:
        raise RegionBlurError(f"{description}路径需要包含文件扩展名。")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def preview_frame(
    video: str | os.PathLike[str],
    timestamp: float,
    regions: Sequence[BlurRegion | Mapping[str, object] | object],
    output: str | os.PathLike[str],
) -> Path:
    """生成选定时间点的实际打码预览图片，格式由输出扩展名决定。"""

    source = Path(video).expanduser()
    raw = probe_video(source)
    info = _VideoInfo(float(raw["duration"]), int(raw["width"]), int(raw["height"]))
    try:
        timestamp = float(timestamp)
    except (TypeError, ValueError) as error:
        raise RegionBlurError("预览时间必须是有效秒数。") from error
    if not math.isfinite(timestamp) or timestamp < 0 or timestamp >= info.duration:
        raise RegionBlurError("预览时间必须位于视频时长范围内。")
    selected = _regions(regions, info)
    target = _target(source, output, "预览图片输出")
    # 预览滤镜以片段起点为 t=0，因此先按绝对时间判断生效区域。
    graph = _filter_graph(selected, preview_at=timestamp)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.stem}-", suffix=target.suffix, dir=target.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        _run(
            [
                _binary("ffmpeg"), "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                "-ss", f"{timestamp:.6f}", "-i", str(source.resolve()), "-filter_complex", graph,
                "-map", "[outv]", "-frames:v", "1", str(temporary),
            ],
            "预览帧生成失败",
        )
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RegionBlurError("FFmpeg 未生成有效的预览图片。")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def export_video(
    video: str | os.PathLike[str],
    regions: Sequence[BlurRegion | Mapping[str, object] | object],
    output: str | os.PathLike[str],
    *,
    crf: int = 20,
    preset: str = "medium",
) -> Path:
    """导出固定区域模糊副本，保留完整时长、画面尺寸和原音轨。"""

    source = Path(video).expanduser()
    raw = probe_video(source)
    info = _VideoInfo(float(raw["duration"]), int(raw["width"]), int(raw["height"]))
    selected = _regions(regions, info)
    if not isinstance(crf, int) or not 0 <= crf <= 51:
        raise RegionBlurError("CRF 必须是 0 到 51 之间的整数。")
    if preset not in {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"}:
        raise RegionBlurError("编码预设无效。")
    target = _target(source, output, "成片输出")
    graph = _filter_graph(selected)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.stem}-", suffix=target.suffix, dir=target.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        _run(
            [
                _binary("ffmpeg"), "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                "-i", str(source.resolve()), "-filter_complex", graph, "-map", "[outv]", "-map", "0:a?",
                "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(temporary),
            ],
            "视频导出失败",
        )
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RegionBlurError("FFmpeg 未生成有效的视频文件。")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
