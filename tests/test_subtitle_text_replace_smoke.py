import os
import subprocess
import sys
from pathlib import Path


def test_subtitle_text_replace_smoke_runs_cli_and_saves_web_preview(tmp_path):
    root = Path(__file__).resolve().parents[1]
    screenshot = tmp_path / "替换预览.png"
    environment = os.environ.copy()
    environment["TMPDIR"] = str(tmp_path)
    environment["CAPTIONCUT_REPLACE_SMOKE_SCREENSHOT"] = str(screenshot)

    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "smoke_subtitle_text_replace.py")],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
    )

    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    assert "字幕文本替换冒烟通过" in result.stdout
    assert str(screenshot) in result.stdout
    assert screenshot.is_file()
    assert screenshot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
