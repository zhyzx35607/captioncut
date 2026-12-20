"""从字幕中选择片段，拼接视频并重排字幕时间轴。"""

from __future__ import annotations

import json
import math
import os
import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from ..subtitle_styles import normalize_style
from ..subtitles import SubtitleCue, write_srt
from ..video.render import (
    _filter_path,
    _styled_ass_contents,
    _video_info,
    _VideoSize,
    ffprobe_duration,
)
from .fonts import resolve_subtitle_font


class MontageError(RuntimeError):
    """可直接展示给网页或命令行用户的片段拼接错误。"""


@dataclass(frozen=True, slots=True)
class MontageSegment:
    """拼接计划中的源视频区间及其在新时间线上的起点。"""

    start: float
    end: float
    output_start: float


@dataclass(frozen=True, slots=True)
class MontagePlan:
    """视频区间和字幕都已映射到最终时间线的拼接计划。"""

    segments: tuple[MontageSegment, ...]
    duration: float
    subtitles: tuple[SubtitleCue, ...]


@dataclass(frozen=True, slots=True)
class MontagePreview:
    """精选视频中已烧录字幕的预览帧时间与文字。"""

    time: float
    text: str


def _finite(value: object, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{label}必须是数字。") from error
    if not math.isfinite(number):
        raise ValueError(f"{label}必须是有限数值。")
    return number


def _cue_value(cue: object, name: str) -> object:
    if isinstance(cue, Mapping):
        return cue.get(name)
    return getattr(cue, name, None)


def _rows(cues: Iterable[object]) -> list[tuple[float, float, str]]:
    result = []
    for index, cue in enumerate(cues, 1):
        start = _finite(_cue_value(cue, "start"), f"第 {index} 条字幕起点")
        end = _finite(_cue_value(cue, "end"), f"第 {index} 条字幕终点")
        text = str(_cue_value(cue, "text") or "").strip()
        if end <= start:
            raise ValueError(f"第 {index} 条字幕时间范围无效。")
        result.append((start, end, text))
    return result


def create_plan(
    cues: Iterable[object],
    selected_indices: Iterable[int],
    duration: float,
    pre_roll: float = 0.0,
    post_roll: float = 0.0,
) -> MontagePlan:
    """根据字幕行索引生成按源视频顺序拼接的区间及新 SRT 时间轴。"""

    length = _finite(duration, "视频时长")
    before = _finite(pre_roll, "片段前保留时长")
    after = _finite(post_roll, "片段后保留时长")
    if length <= 0:
        raise ValueError("视频时长必须大于 0 秒。")
    if before < 0 or after < 0:
        raise ValueError("片段前后保留时长不能小于 0 秒。")

    rows = _rows(cues)
    indices = []
    for raw_index in selected_indices:
        if isinstance(raw_index, bool) or not isinstance(raw_index, int):
            raise ValueError("所选字幕序号无效。")
        if raw_index < 0 or raw_index >= len(rows):
            raise ValueError("所选字幕序号超出范围。")
        if raw_index not in indices:
            indices.append(raw_index)
    if not indices:
        raise ValueError("请至少勾选一条字幕。")

    intervals = []
    for index in indices:
        cue_start, cue_end, text = rows[index]
        if not text or cue_end <= 0 or cue_start >= length:
            continue
        start = round(max(0.0, cue_start - before), 6)
        end = round(min(length, cue_end + after), 6)
        if end > start:
            intervals.append((start, end))
    intervals.sort()
    if not intervals:
        raise ValueError("所选字幕不能为空。")

    merged: list[list[float]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1] + 1e-9:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])

    segments = []
    output_start = 0.0
    for start, end in merged:
        segments.append(MontageSegment(start, end, round(output_start, 6)))
        output_start = round(output_start + end - start, 6)

    remapped: list[SubtitleCue] = []
    seen: set[tuple[float, float, str]] = set()
    for source_index, (cue_start, cue_end, text) in sorted(
        enumerate(rows), key=lambda item: (item[1][0], item[1][1], item[0])
    ):
        del source_index
        if not text:
            continue
        for segment in segments:
            start = max(cue_start, segment.start)
            end = min(cue_end, segment.end)
            if end <= start:
                continue
            mapped_start = segment.output_start + start - segment.start
            mapped_end = segment.output_start + end - segment.start
            key = (round(mapped_start, 6), round(mapped_end, 6), text)
            if key in seen:
                continue
            seen.add(key)
            remapped.append(SubtitleCue(mapped_start, mapped_end, text))
    remapped.sort(key=lambda cue: (cue.start, cue.end, cue.text))

    return MontagePlan(tuple(segments), output_start, tuple(remapped))


def _binary(name: str) -> str:
    binary = shutil.which(name)
    if binary is None:
        raise MontageError(f"找不到 {name}，请先安装 FFmpeg 并确保它在 PATH 中。")
    return binary


def _has_audio(video: Path) -> bool:
    result = subprocess.run(
        [
            _binary("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "json",
            str(video),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise MontageError(f"无法读取视频音轨：{result.stderr.strip() or 'ffprobe 执行失败'}")
    try:
        streams = json.loads(result.stdout).get("streams", [])
    except (json.JSONDecodeError, AttributeError) as error:
        raise MontageError("无法解析视频音轨信息。") from error
    return any(stream.get("codec_type") == "audio" for stream in streams if isinstance(stream, dict))


def _filter_graph(segments: tuple[MontageSegment, ...], has_audio: bool) -> str:
    filters = []
    inputs = []
    for index, segment in enumerate(segments):
        start = f"{segment.start:.6f}"
        end = f"{segment.end:.6f}"
        filters.append(
            f"[0:v:0]trim=start={start}:end={end},setpts=PTS-STARTPTS,"
            f"scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1,format=yuv420p[v{index}]"
        )
        inputs.append(f"[v{index}]")
        if has_audio:
            filters.append(
                f"[0:a:0]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,"
                f"aresample=48000[a{index}]"
            )
            inputs.append(f"[a{index}]")
    filters.append(
        "".join(inputs)
        + f"concat=n={len(segments)}:v=1:a={1 if has_audio else 0}[outv]"
        + ("[outa]" if has_audio else "")
    )
    return ";".join(filters)


@contextmanager
def _subtitle_assets(
    source: Path,
    plan: MontagePlan,
    style: Mapping[str, object] | None,
    font_path: str | os.PathLike[str] | None,
) -> Iterator[str]:
    normalized = normalize_style(style)
    font = resolve_subtitle_font(plan.subtitles, str(normalized["font_family"]), font_path)
    normalized["font_family"] = font.family
    _, size = _video_info(source)
    size = _VideoSize(size.width // 2 * 2, size.height // 2 * 2)
    contents = _styled_ass_contents(plan.subtitles, 0, plan.duration, size, normalized)
    with tempfile.TemporaryDirectory(prefix="captioncut-montage-") as temporary:
        folder = Path(temporary)
        fonts = folder / "fonts"
        fonts.mkdir()
        shutil.copyfile(font.path, fonts / f"caption{font.path.suffix}")
        subtitles = folder / "captions.ass"
        subtitles.write_text(contents, encoding="utf-8")
        yield f"ass=filename='{_filter_path(subtitles)}':fontsdir='{_filter_path(fonts)}'"


def _append_output(command: list[str], video: str, audio: str | None, output: Path) -> None:
    command.extend(["-map", f"[{video}]"])
    if audio is not None:
        command.extend(["-map", f"[{audio}]"])
    command.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"])
    if audio is not None:
        command.extend(["-c:a", "aac", "-b:a", "192k"])
    command.extend(["-movflags", "+faststart", str(output)])


def _run_ffmpeg(command: list[str], label: str) -> None:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode:
        if "No such filter" in result.stderr and "'ass'" in result.stderr:
            raise MontageError(
                "当前 FFmpeg 缺少 ass 字幕滤镜，请安装带 libass 的 FFmpeg，"
                "并运行 ffmpeg -filters 确认包含 ass；安装方法见 README 的系统要求与安装。"
            )
        detail = result.stderr.strip().splitlines()
        message = detail[-1] if detail else f"FFmpeg 执行失败（退出码 {result.returncode}）"
        raise MontageError(f"{label}：{message}")


def export_montage(
    video_path: str | os.PathLike[str],
    cues: Iterable[object],
    selected_indices: Iterable[int],
    output_video: str | os.PathLike[str],
    output_srt: str | os.PathLike[str],
    pre_roll: float = 0.0,
    post_roll: float = 0.0,
    burn_subtitles: bool = False,
    burned_output_video: str | os.PathLike[str] | None = None,
    style: Mapping[str, object] | None = None,
    font_path: str | os.PathLike[str] | None = None,
) -> MontagePlan:
    """拼接视频和声音并写出重排 SRT，可额外导出同时间轴的烧录字幕成片。"""

    if not isinstance(burn_subtitles, bool):
        raise ValueError("字幕烧录选项必须是布尔值。")
    source = Path(video_path).expanduser()
    target = Path(output_video).expanduser()
    subtitle_target = Path(output_srt).expanduser()
    burned_target = None
    if burn_subtitles:
        burned_target = (
            Path(burned_output_video).expanduser() if burned_output_video is not None
            else target.with_name(f"{target.stem}_烧录字幕{target.suffix or '.mp4'}")
        )
    if not source.is_file():
        raise ValueError(f"视频文件不存在：{source}")
    outputs = [target, subtitle_target] + ([burned_target] if burned_target is not None else [])
    for output in outputs:
        if output.resolve() == source.resolve() or (output.exists() and os.path.samefile(source, output)):
            raise ValueError("导出文件不能覆盖源视频。")
    if len({output.resolve() for output in outputs}) != len(outputs):
        raise ValueError("视频和字幕必须使用不同的导出路径。")
    duration = ffprobe_duration(source)
    plan = create_plan(cues, selected_indices, duration, pre_roll, post_roll)
    has_audio = _has_audio(source)

    target.parent.mkdir(parents=True, exist_ok=True)
    subtitle_target.parent.mkdir(parents=True, exist_ok=True)
    if burned_target is not None:
        burned_target.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(4)
    video_tmp = target.with_name(f".{target.stem}-{token}{target.suffix or '.mp4'}")
    subtitle_tmp = subtitle_target.with_name(f".{subtitle_target.stem}-{token}{subtitle_target.suffix or '.srt'}")
    burned_tmp = (
        burned_target.with_name(f".{burned_target.stem}-{token}{burned_target.suffix or '.mp4'}")
        if burned_target is not None else None
    )
    assets = _subtitle_assets(source, plan, style, font_path) if burn_subtitles else nullcontext(None)
    try:
        with assets as subtitle_filter:
            graph = _filter_graph(plan.segments, has_audio)
            if subtitle_filter is not None:
                graph += f";[outv]split=2[plainv][captionv];[captionv]{subtitle_filter}[burnv]"
                if has_audio:
                    graph += ";[outa]asplit=2[plaina][burna]"
            command = [
                _binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source), "-filter_complex", graph,
            ]
            _append_output(
                command,
                "plainv" if burn_subtitles else "outv",
                ("plaina" if burn_subtitles else "outa") if has_audio else None,
                video_tmp,
            )
            if burned_tmp is not None:
                _append_output(command, "burnv", "burna" if has_audio else None, burned_tmp)
            _run_ffmpeg(command, "视频拼接失败")
        write_srt(plan.subtitles, subtitle_tmp)
        video_tmp.replace(target)
        subtitle_tmp.replace(subtitle_target)
        if burned_tmp is not None and burned_target is not None:
            burned_tmp.replace(burned_target)
    finally:
        video_tmp.unlink(missing_ok=True)
        subtitle_tmp.unlink(missing_ok=True)
        if burned_tmp is not None:
            burned_tmp.unlink(missing_ok=True)
    return plan


def preview_montage(
    video_path: str | os.PathLike[str],
    cues: Iterable[object],
    selected_indices: Iterable[int],
    output_image: str | os.PathLike[str],
    pre_roll: float = 0.0,
    post_roll: float = 0.0,
    style: Mapping[str, object] | None = None,
    font_path: str | os.PathLike[str] | None = None,
) -> MontagePreview:
    """用精选成片的同一时间轴、字体与 ASS 滤镜生成真实烧录预览帧。"""

    source = Path(video_path).expanduser()
    target = Path(output_image).expanduser()
    if not source.is_file():
        raise ValueError(f"视频文件不存在：{source}")
    if target.resolve() == source.resolve() or (target.exists() and os.path.samefile(source, target)):
        raise ValueError("预览文件不能覆盖源视频。")
    plan = create_plan(cues, selected_indices, ffprobe_duration(source), pre_roll, post_roll)
    cue = plan.subtitles[0]
    timestamp = (cue.start + cue.end) / 2
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.stem}-{secrets.token_hex(4)}{target.suffix or '.jpg'}")
    try:
        with _subtitle_assets(source, plan, style, font_path) as subtitle_filter:
            graph = _filter_graph(plan.segments, False) + f";[outv]{subtitle_filter}[previewv]"
            command = [
                _binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source), "-filter_complex", graph,
                "-map", "[previewv]", "-ss", f"{timestamp:.6f}", "-frames:v", "1",
                "-q:v", "2", "-update", "1", str(temporary),
            ]
            _run_ffmpeg(command, "字幕烧录预览失败")
        if not temporary.is_file() or not temporary.stat().st_size:
            raise MontageError("未能生成字幕烧录预览，请选择时间范围更长的字幕片段。")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return MontagePreview(timestamp, cue.text)


__all__ = [
    "MontageError",
    "MontagePlan",
    "MontagePreview",
    "MontageSegment",
    "create_plan",
    "export_montage",
    "preview_montage",
]
