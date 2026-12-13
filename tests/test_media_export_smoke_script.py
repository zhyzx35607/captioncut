from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_media_export_smoke_script_runs_against_real_video(tmp_path: Path) -> None:
    source = ROOT / "tests" / "fixtures" / "sample.mp4"
    output = tmp_path / "exported.mp4"
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "smoke_media_export.py"),
            "--input",
            str(source),
            "--output",
            str(output),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "真实媒体冒烟测试通过" in result.stdout
    assert "CaptionCut CLI 已处理字幕" in result.stdout
    assert output.is_file() and output.stat().st_size > 0

    metadata = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type:format=duration",
                "-of",
                "json",
                str(output),
            ],
            text=True,
        )
    )
    assert any(stream["codec_type"] == "video" for stream in metadata["streams"])
    assert abs(float(metadata["format"]["duration"]) - 3.0) < 0.5
