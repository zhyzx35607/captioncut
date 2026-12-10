from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.subtitles import parse_srt


ROOT = Path(__file__).resolve().parents[1]


def test_chapters_cli_exports_two_clips_and_matching_subtitles(tmp_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x14273b:s=320x180:r=12:d=3",
            "-vf",
            "drawbox=x='20+20*sin(t)':y=50:w=100:h=80:color=0xf0b54a:t=fill",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subtitles = tmp_path / "chapters.srt"
    long_chapter_title = "第1章：" + "𐐀" * 80
    subtitles.write_text(
        f"1\n00:00:00,000 --> 00:00:01,500\n{long_chapter_title}\n\n"
        "2\n00:00:01,250 --> 00:00:01,750\n跨越分段边界的字幕\n\n"
        "3\n00:00:01,500 --> 00:00:02,100\n第2章：正文\n\n"
        "4\n00:00:02,250 --> 00:00:02,750\n细节内容\n",
        encoding="utf-8",
    )
    output_dir = tmp_path / "clips"
    plan_file = tmp_path / "片段计划.json"
    command = [
        sys.executable,
        "-m",
        "captioncut",
        "chapters",
        str(video),
        "--subtitles",
        str(subtitles),
        "--output",
        str(output_dir),
    ]
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    subprocess.run(
        [*command, "--chapters", "--plan-output", str(plan_file), "--dry-run"],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    assert [(segment["start"], segment["end"]) for segment in plan] == [(0, 1.5), (1.5, 3)]
    plan[0]["name"] = "开场精选"
    plan[0]["start"] = 0.2
    plan[0]["end"] = 1.25
    plan[1]["name"] = "正文"
    plan[1]["start"] = 1.25
    plan[1]["end"] = 2.75
    plan_file.write_text(json.dumps(plan[::-1], ensure_ascii=False), encoding="utf-8")
    subprocess.run(
        [*command, "--segments", str(plan_file), "--font-size", "24"],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    for invalid_plan in ("[null]", '[{"name":"无效","start":null,"end":1}]'):
        plan_file.write_text(invalid_plan, encoding="utf-8")
        result = subprocess.run(
            [*command, "--segments", str(plan_file), "--duration", "3", "--dry-run"],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env=environment,
        )
        assert result.returncode != 0
        assert "Traceback" not in result.stderr
        assert "第 1 个片段" in result.stderr

    videos = sorted(output_dir.glob("*.mp4"))
    assert len(videos) == 2
    assert [path.stem for path in videos] == ["01_开场精选", "02_正文"]
    assert {path.with_suffix(".srt").name for path in videos} == {
        path.name for path in output_dir.glob("*.srt")
    }
    expected_subtitles = [
        [
            (0, 1.05, long_chapter_title),
        ],
        [
            (0, 0.25, long_chapter_title),
            (0, 0.5, "跨越分段边界的字幕"),
            (0.25, 0.85, "第2章：正文"),
            (1.0, 1.5, "细节内容"),
        ],
    ]
    expected_durations = [1.05, 1.5]
    for video_clip, expected_cues, expected_duration in zip(
        videos, expected_subtitles, expected_durations, strict=True
    ):
        assert len(video_clip.stem.encode("utf-8")) <= 183
        metadata = json.loads(
            subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    str(video_clip),
                ],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
        assert float(metadata["format"]["duration"]) == pytest.approx(expected_duration, abs=0.12)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(video_clip), "-f", "null", "-"],
            check=True,
            capture_output=True,
        )

        cues = parse_srt(video_clip.with_suffix(".srt").read_text(encoding="utf-8"))
        assert [(cue.start, cue.end, cue.text) for cue in cues] == expected_cues
