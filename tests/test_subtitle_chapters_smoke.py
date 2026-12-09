from pathlib import Path

from captioncut.subtitle_chapters import detect_chapter_markers, export_segments, generate_segments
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
