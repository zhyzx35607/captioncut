from pathlib import Path

from captioncut.subtitle_chapters import (
    detect_chapter_markers,
    edit_segment,
    export_segments,
    generate_segments,
    segments_from_points,
    sort_segments,
)
from captioncut.subtitles import SubtitleCue, read_srt
from captioncut.video.render import ffprobe_duration


FIXTURE = Path(__file__).parent / "fixtures" / "sample.mp4"


def test_chapter_markers_generate_and_export_matching_video_and_srt(tmp_path: Path) -> None:
    duration = ffprobe_duration(FIXTURE)
    cues = [
        SubtitleCue(0, 0.3, "第1章 开始"),
        SubtitleCue(0.2, 0.8, "第一段字幕"),
        SubtitleCue(1.5, 1.8, "Chapter 2 后半段"),
        SubtitleCue(1.8, min(2.5, duration), "第二段字幕"),
    ]

    markers = detect_chapter_markers(cues)
    segments = generate_segments(cues, duration, markers)
    assert len(segments) == 2

    exported = export_segments(FIXTURE, segments, cues, tmp_path / "章节")
    assert [Path(row["video"]).name for row in exported] == ["第1章_开始.mp4", "Chapter_2_后半段.mp4"]
    assert [round(ffprobe_duration(row["video"]), 2) for row in exported] == [1.5, round(duration - 1.5, 2)]
    assert read_srt(exported[0]["subtitle"]) == [
        SubtitleCue(0, 0.3, "第1章 开始"),
        SubtitleCue(0.2, 0.8, "第一段字幕"),
    ]
    assert read_srt(exported[1]["subtitle"]) == [
        SubtitleCue(0, 0.3, "Chapter 2 后半段"),
        SubtitleCue(0.3, 1.0, "第二段字幕"),
    ]


def test_time_point_segments_can_be_renamed_sorted_and_exported(tmp_path: Path) -> None:
    duration = ffprobe_duration(FIXTURE)
    cues = [
        SubtitleCue(0.2, 0.9, "第一段字幕"),
        SubtitleCue(1.0, 1.8, "跨越分段边界的字幕"),
        SubtitleCue(1.6, 2.8, "第二段字幕"),
    ]

    segments = segments_from_points(cues, duration, [1.25])
    assert [(segment.start, segment.end) for segment in segments] == [
        (0.0, 1.25),
        (1.25, duration),
    ]
    segments[1] = edit_segment(segments[1], title="后半段精选")
    ordered = sort_segments(reversed(segments))
    assert [segment.title for segment in ordered] == ["第一段字幕", "后半段精选"]

    exported = export_segments(FIXTURE, ordered, cues, tmp_path / "指定时间点")
    assert [round(ffprobe_duration(row["video"]), 2) for row in exported] == [1.25, 1.75]
    assert read_srt(exported[0]["subtitle"]) == [
        SubtitleCue(0.2, 0.9, "第一段字幕"),
        SubtitleCue(1.0, 1.25, "跨越分段边界的字幕"),
    ]
    assert read_srt(exported[1]["subtitle"]) == [
        SubtitleCue(0.0, 0.55, "跨越分段边界的字幕"),
        SubtitleCue(0.35, 1.55, "第二段字幕"),
    ]
