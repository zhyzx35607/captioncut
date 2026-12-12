"""字幕精华合集的真实 FFmpeg 冒烟验证。"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from captioncut.subtitles import SubtitleCue, read_srt
from captioncut.transcript_montage import create_plan, export_montage


def test_highlight_reel_merges_padding_and_remaps_selected_timeline():
    """第一、第三句导出后保持顺序，重叠留白只拼接一次。"""
    cues = [
        SubtitleCue(0.20, 0.60, "第一段"),
        SubtitleCue(0.55, 1.00, "重叠段"),
        SubtitleCue(2.00, 2.40, "第三段"),
    ]

    plan = create_plan(cues, [0, 1, 2], 3.0, pre_roll=0.1, post_roll=0.1)

    assert [(segment.start, segment.end) for segment in plan.segments] == [
        (0.1, 1.1),
        (1.9, 2.5),
    ]
    assert plan.duration == pytest.approx(1.6)
    assert [(cue.start, cue.end, cue.text) for cue in plan.subtitles] == [
        (pytest.approx(0.1), pytest.approx(0.5), "第一段"),
        (pytest.approx(0.45), pytest.approx(0.9), "重叠段"),
        (pytest.approx(1.1), pytest.approx(1.5), "第三段"),
    ]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要本机 FFmpeg")
def test_highlight_reel_real_export_first_and_third_segments(tmp_path: Path):
    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    output = tmp_path / "精彩合集.mp4"
    subtitle = tmp_path / "精彩合集.srt"
    cues = [
        SubtitleCue(0.1, 0.5, "第一段"),
        SubtitleCue(1.0, 1.4, "第二段"),
        SubtitleCue(2.0, 2.4, "第三段"),
    ]

    plan = export_montage(
        source,
        cues,
        [0, 2],
        output,
        subtitle,
        pre_roll=0.1,
        post_roll=0.1,
    )

    probe = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type",
                "-of",
                "json",
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    assert float(probe["format"]["duration"]) == pytest.approx(plan.duration, abs=0.08)
    assert any(stream["codec_type"] == "audio" for stream in probe["streams"])
    remapped = read_srt(subtitle)
    assert [cue.text for cue in remapped] == ["第一段", "第三段"]
    assert [cue.start for cue in remapped] == pytest.approx([0.1, 0.7], abs=0.01)
    assert remapped[1].end == pytest.approx(1.1, abs=0.01)
