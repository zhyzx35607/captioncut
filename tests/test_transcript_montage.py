import json
import shutil
import subprocess
from pathlib import Path

import pytest

from captioncut.subtitles import SubtitleCue, read_srt
from captioncut.transcript_montage import create_plan, export_montage


def test_plan_merges_overlapping_ranges_and_maps_cues_once():
    cues = [
        SubtitleCue(0.2, 0.8, "第一句"),
        SubtitleCue(0.7, 1.0, "第二句"),
        SubtitleCue(1.8, 2.2, "第三句"),
        SubtitleCue(0.2, 0.8, "第一句"),
    ]

    plan = create_plan(cues, [2, 3, 1, 0], 3.0, pre_roll=0.1, post_roll=0.1)

    assert [(part.start, part.end, part.output_start) for part in plan.segments] == [
        (0.1, 1.1, 0.0),
        (1.7, 2.3, 1.0),
    ]
    assert plan.duration == pytest.approx(1.6)
    assert [(cue.start, cue.end, cue.text) for cue in plan.subtitles] == [
        (pytest.approx(0.1), pytest.approx(0.7), "第一句"),
        (pytest.approx(0.6), pytest.approx(0.9), "第二句"),
        (pytest.approx(1.1), pytest.approx(1.5), "第三句"),
    ]


@pytest.mark.parametrize(
    ("cue", "pre_roll", "post_roll"),
    [
        ({"start": -0.2, "end": -0.1, "text": "视频开始前"}, 0, 0.3),
        ({"start": 1.1, "end": 1.2, "text": "视频结束后"}, 0.3, 0),
    ],
)
def test_plan_skips_cues_outside_video_even_when_padding_reaches_it(cue, pre_roll, post_roll):
    with pytest.raises(ValueError, match="所选字幕不能为空"):
        create_plan([cue], [0], 1.0, pre_roll=pre_roll, post_roll=post_roll)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要本机 FFmpeg")
def test_export_montage_keeps_audio_duration_and_remapped_srt(tmp_path: Path):
    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    cues = [
        SubtitleCue(0.1, 0.5, "开场保留"),
        SubtitleCue(1.0, 1.4, "中段保留"),
        SubtitleCue(2.0, 2.4, "结尾保留"),
    ]
    video = tmp_path / "精华.mp4"
    subtitle = tmp_path / "精华.srt"

    plan = export_montage(source, cues, [2, 0, 1], video, subtitle)

    info = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(video)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    duration = float(info["format"]["duration"])
    assert duration == pytest.approx(plan.duration, abs=0.08)
    assert any(stream["codec_type"] == "audio" for stream in info["streams"])
    assert [cue.text for cue in read_srt(subtitle)] == ["开场保留", "中段保留", "结尾保留"]
    assert [cue.start for cue in read_srt(subtitle)] == pytest.approx([0.0, 0.4, 0.8])
