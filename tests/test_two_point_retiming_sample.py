"""双点字幕校准的可重复实跑烟测。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from captioncut.subtitles import parse_srt, serialize_srt
from captioncut.two_point_retiming import apply_two_point_retiming


ROOT = Path(__file__).parents[1]
SAMPLE_DIR = ROOT / "examples" / "two_point_retiming"


def test_sample_generator_creates_original_video_and_drifting_subtitles(tmp_path):
    subprocess.run(
        [
            sys.executable,
            str(SAMPLE_DIR / "generate_sample.py"),
            "--output-dir",
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    video = tmp_path / "原创夜航短片.mp4"
    subtitles = tmp_path / "人为漂移字幕.srt"
    assert video.exists() and video.stat().st_size > 1000
    cues = parse_srt(subtitles.read_text(encoding="utf-8"))
    assert cues[1].start == 2
    assert cues[5].start == 12
    assert float(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video),
            ],
            text=True,
        )
    ) >= 21.9


def test_sample_two_point_mapping_preview_undo_apply_and_export(tmp_path):
    source = SAMPLE_DIR / "人为漂移字幕.srt"
    if not source.exists():
        subprocess.run(
            [sys.executable, str(SAMPLE_DIR / "generate_sample.py"), "--output-dir", str(tmp_path)],
            check=True,
        )
        source = tmp_path / "人为漂移字幕.srt"
    original_text = source.read_text(encoding="utf-8")
    original = parse_srt(original_text)
    preview = apply_two_point_retiming(
        original,
        source_a=2,
        target_a=3,
        source_b=12,
        target_b=15,
    )
    seventh = next(cue for cue in preview if cue.start == 9)
    assert seventh.text == "航线尽头出现新的光点。"
    assert preview[1].start == 3
    assert preview[5].start == 15
    # 撤销等同于丢弃预览，源文本仍保持原始时间戳。
    assert parse_srt(original_text)[3].start == 7
    exported = tmp_path / "应用后的字幕.srt"
    exported.write_text(serialize_srt(preview), encoding="utf-8")
    exported_cues = parse_srt(exported.read_text(encoding="utf-8"))
    assert exported_cues[3].start == 9
    assert source.read_text(encoding="utf-8") == original_text
