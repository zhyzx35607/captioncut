"""字幕精华合集命令行的真实导出验证。"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from captioncut.cli import main
from captioncut.subtitles import read_srt


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要本机 FFmpeg")
def test_highlight_reel_cli_exports_selected_video_and_remapped_srt(tmp_path: Path) -> None:
    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "精彩合集.mp4"
    srt_output = tmp_path / "精彩合集.srt"
    subtitles.write_text(
        "1\n00:00:00,100 --> 00:00:00,500\n第一段\n\n"
        "2\n00:00:01,000 --> 00:00:01,400\n第二段\n\n"
        "3\n00:00:02,000 --> 00:00:02,400\n第三段\n",
        encoding="utf-8",
    )

    result = main(
        [
            "highlight-reel",
            str(source),
            "--subtitles",
            str(subtitles),
            "--select",
            "3,1",
            "--padding",
            "0.1",
            "--output",
            str(output),
            "--srt-output",
            str(srt_output),
        ]
    )

    assert result == 0
    assert output.is_file()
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
    assert float(probe["format"]["duration"]) == pytest.approx(1.2, abs=0.08)
    assert any(stream["codec_type"] == "audio" for stream in probe["streams"])
    cues = read_srt(srt_output)
    assert [cue.text for cue in cues] == ["第一段", "第三段"]
    assert [cue.start for cue in cues] == pytest.approx([0.1, 0.7], abs=0.01)
