"""导出字幕选段对应的视频片段和重置时间轴的 SRT。"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from ..subtitle_chapters import Segment
from ..subtitles import SubtitleCue, clip_cues, write_srt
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


__all__ = ["Segment", "clip_quote_cues", "export_quote_clips"]
