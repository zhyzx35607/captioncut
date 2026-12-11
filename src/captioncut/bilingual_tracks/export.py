"""双语字幕的 FFmpeg 视频与合并 SRT 导出。"""

from __future__ import annotations

import os
from pathlib import Path

from ..subtitles import clip_cues, shift_cues, write_srt
from ..video.render import render_video
from . import BilingualTrack, DisplayMode


def export_bilingual_video(
    video: str | os.PathLike[str],
    track: BilingualTrack,
    output: str | os.PathLike[str],
    *,
    mode: DisplayMode = "bilingual",
    subtitles_output: str | os.PathLike[str] | None = None,
    offset: float = 0,
    start: float | None = None,
    end: float | None = None,
    font_size: int = 40,
    position: int | str = 8,
    style: dict[str, object] | None = None,
    crf: int = 18,
) -> Path:
    """将已对齐的双语轨道烧录到视频，并可另存合并后的 SRT。

    双语条目以一条 SRT 字幕中的两行表示，第一语言在上、第二语言在下。
    对齐完成后统一应用时间偏移。输入字幕轨道和源视频只读，导出路径必须另行指定。
    """

    if mode not in {"primary", "secondary", "bilingual"}:
        raise ValueError("字幕显示模式请选择 primary、secondary 或 bilingual。")
    source = Path(video).expanduser()
    target = Path(output).expanduser()
    srt_target = Path(subtitles_output).expanduser() if subtitles_output is not None else None
    source_paths = track.source_paths
    protected_inputs = {source.resolve()}
    if source_paths is not None:
        protected_inputs.update(Path(path).expanduser().resolve() for path in source_paths)
    if target.resolve() in protected_inputs:
        raise ValueError("成片输出路径不能覆盖输入视频或导入字幕。")
    if srt_target is not None:
        protected = {*protected_inputs, target.resolve()}
        if srt_target.resolve() in protected:
            raise ValueError("合并字幕输出路径不能覆盖输入视频、导入字幕或视频成片。")

    cues = shift_cues(track.visible_cues(mode), offset)
    render_video(
        source,
        cues,
        target,
        start=start,
        end=end,
        font_size=font_size,
        position=position,
        burn_subtitles=True,
        crf=crf,
        style=style,
    )
    if srt_target is not None:
        clipped = clip_cues(cues, 0 if start is None else start, end)
        write_srt(clipped, srt_target)
    return target

