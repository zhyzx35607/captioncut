import os
import subprocess
import sys
from pathlib import Path

from captioncut.subtitles import SubtitleCue, read_srt


def test_subtitle_text_replace_smoke_runs_cli_and_downloads_web_srt(tmp_path):
    root = Path(__file__).resolve().parents[1]
    screenshot = tmp_path / "替换预览.png"
    downloaded_srt = tmp_path / "网页下载.srt"
    operation_log = tmp_path / "操作记录.log"
    environment = os.environ.copy()
    environment["TMPDIR"] = str(tmp_path)
    environment["CAPTIONCUT_REPLACE_SMOKE_SCREENSHOT"] = str(screenshot)
    environment["CAPTIONCUT_REPLACE_SMOKE_DOWNLOAD"] = str(downloaded_srt)
    environment["CAPTIONCUT_REPLACE_SMOKE_LOG"] = str(operation_log)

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
    assert str(downloaded_srt) in result.stdout
    assert read_srt(downloaded_srt) == [
        SubtitleCue(0.125, 0.725, "张晓明说：张晓明你好。"),
        SubtitleCue(1.234, 1.834, "欢迎来到这里。\n张晓明负责字幕。"),
        SubtitleCue(2.001, 2.777, "李小红保持不变。"),
    ]
    assert operation_log.is_file()
    assert "浏览器：重读下载文件" in operation_log.read_text(encoding="utf-8")
