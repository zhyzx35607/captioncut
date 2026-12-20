"""导出字幕选段对应的视频片段和重置时间轴的 SRT。"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from contextlib import ExitStack
from pathlib import Path

from ..subtitle_chapters import Segment
from ..subtitles import SubtitleCue, clip_cues, read_srt, read_vtt, write_srt
from ..video.render import render_video


def clip_quote_cues(
    cues: Iterable[SubtitleCue], start: float, end: float
) -> list[SubtitleCue]:
    """截取与片段相交的字幕，并将时间轴重置到片段起点。"""

    return clip_cues(cues, start, end)


def _filename(title: str) -> str:
    name = re.sub(r"[^\w.-]+", "_", title, flags=re.UNICODE).strip("._")
    name = name.encode("utf-8")[:180].decode("utf-8", errors="ignore").strip("._")
    return name or "片段"


def export_quote_clips(
    video: str | Path,
    clips: Iterable[Segment],
    cues: Iterable[SubtitleCue],
    output_dir: str | Path,
    *,
    style: Mapping[str, object] | None = None,
) -> list[dict[str, float | str]]:
    """逐段导出 MP4 和对应 SRT，片段时间使用源视频时间轴。"""

    source = Path(video)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    cue_list = list(cues)
    results: list[dict[str, float | str]] = []
    used_names: set[str] = set()

    for clip in clips:
        base = _filename(clip.title)
        name = base
        occurrence = 2
        while name in used_names:
            name = f"{base}_{occurrence}"
            occurrence += 1
        used_names.add(name)

        video_target = destination / f"{name}.mp4"
        subtitle_target = destination / f"{name}.srt"
        render_video(
            source,
            cue_list,
            video_target,
            start=clip.start,
            end=clip.end,
            style=style,
        )
        write_srt(clip_quote_cues(cue_list, clip.start, clip.end), subtitle_target)
        results.append(
            {
                "video": str(video_target),
                "subtitle": str(subtitle_target),
                "start": clip.start,
                "end": clip.end,
            }
        )

    return results


def _same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def _temporary_output(target: Path, suffix: str, cleanup: ExitStack) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=".captioncut-", suffix=target.suffix or suffix, dir=target.parent
    )
    temporary = Path(name)
    cleanup.callback(temporary.unlink, missing_ok=True)
    os.close(descriptor)
    return temporary


def _publish_output_pair(outputs: tuple[tuple[Path, Path], ...]) -> None:
    installed: list[Path] = []
    try:
        for temporary, target in outputs:
            os.link(temporary, target)
            installed.append(target)
    except BaseException:
        for target in reversed(installed):
            target.unlink(missing_ok=True)
        raise


def export_subtitle_range_clip(
    video: str | Path,
    subtitle_path: str | Path,
    first_cue: int,
    last_cue: int,
    output_video: str | Path,
    output_srt: str | Path,
) -> dict[str, float | str]:
    """按 SRT/VTT 中从 1 开始的闭区间位置，导出新视频和归零 SRT。"""

    if (
        isinstance(first_cue, bool)
        or isinstance(last_cue, bool)
        or not isinstance(first_cue, int)
        or not isinstance(last_cue, int)
    ):
        raise TypeError("字幕序号必须是整数。")
    if first_cue < 1 or last_cue < first_cue:
        raise ValueError("字幕序号范围无效，须满足 1 ≤ 起始序号 ≤ 结束序号。")

    source = Path(video)
    subtitle_source = Path(subtitle_path)
    cues = (
        read_vtt(subtitle_source)
        if subtitle_source.suffix.lower() == ".vtt"
        else read_srt(subtitle_source)
    )
    if last_cue > len(cues):
        raise ValueError("字幕序号超出可用字幕范围。")
    selected = cues[first_cue - 1 : last_cue]
    start, end = selected[0].start, selected[-1].end
    clipped = clip_quote_cues(selected, start, end)
    video_target = Path(output_video)
    subtitle_target = Path(output_srt)
    for target in (video_target, subtitle_target):
        if any(_same_file(target, original) for original in (source, subtitle_source)):
            raise ValueError("输出文件不能覆盖源视频或源字幕。")
        if target.exists() or target.is_symlink():
            raise ValueError("输出路径已存在，请使用新的文件路径。")
    if _same_file(video_target, subtitle_target):
        raise ValueError("视频与字幕输出路径不能指向同一文件。")

    with ExitStack() as cleanup:
        temporary_video = _temporary_output(video_target, ".mp4", cleanup)
        temporary_srt = _temporary_output(subtitle_target, ".srt", cleanup)
        render_video(source, selected, temporary_video, start=start, end=end)
        write_srt(clipped, temporary_srt)
        _publish_output_pair(
            ((temporary_video, video_target), (temporary_srt, subtitle_target))
        )

    return {
        "video": str(video_target),
        "subtitle": str(subtitle_target),
        "start": start,
        "end": end,
    }


__all__ = [
    "Segment",
    "clip_quote_cues",
    "export_quote_clips",
    "export_subtitle_range_clip",
]
