from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from captioncut.subtitles import parse_srt

ROOT = Path(__file__).resolve().parents[1]
CAPTIONS = (
    "1\n00:00:02,000 --> 00:00:03,000\n开头对白\n\n"
    "2\n00:00:07,000 --> 00:00:08,000\n中间对白\n\n"
    "3\n00:00:12,000 --> 00:00:13,000\n结尾对白\n"
)


def _run_retime(source: Path, command: str = "retime", output: Path | None = None) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    arguments = [
        sys.executable,
        "-m",
        "captioncut",
        command,
        str(source),
        "--source-a",
        "2",
        "--target-a",
        "3",
        "--source-b",
        "12",
        "--target-b",
        "15",
    ]
    if output is not None:
        arguments.extend(["--output", str(output)])
    return subprocess.run(
        arguments,
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )


def test_retime_cli_exports_mapped_subtitles_without_overwriting_source(tmp_path: Path) -> None:
    source = tmp_path / "漂移字幕.srt"
    output = tmp_path / "调整后.srt"
    source.write_text(CAPTIONS, encoding="utf-8")

    result = _run_retime(source, output=output)

    assert result.returncode == 0, result.stderr
    assert "开头（第 1 条）：原时间 2.000–3.000 秒 → 校正后 3.000–4.200 秒" in result.stdout
    assert "中间（第 2 条）：原时间 7.000–8.000 秒 → 校正后 9.000–10.200 秒" in result.stdout
    assert "结尾（第 3 条）：原时间 12.000–13.000 秒 → 校正后 15.000–16.200 秒" in result.stdout
    result = parse_srt(output.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end) for cue in result] == [
        (3.0, 4.2),
        (9.0, 10.2),
        (15.0, 16.2),
    ]
    assert source.read_text(encoding="utf-8") == CAPTIONS


def test_retime_cli_previews_without_output_for_each_alias(tmp_path: Path) -> None:
    source = tmp_path / "漂移字幕.srt"
    source.write_text(CAPTIONS, encoding="utf-8")

    for command in ("subtitle-sync", "sync-subtitles"):
        result = _run_retime(source, command=command)

        assert result.returncode == 0, result.stderr
        assert "开头（第 1 条）：原时间 2.000–3.000 秒 → 校正后 3.000–4.200 秒" in result.stdout
        assert "中间（第 2 条）：原时间 7.000–8.000 秒 → 校正后 9.000–10.200 秒" in result.stdout
        assert "结尾（第 3 条）：原时间 12.000–13.000 秒 → 校正后 15.000–16.200 秒" in result.stdout
        assert "仅预览，未写入文件" in result.stdout
        assert source.read_text(encoding="utf-8") == CAPTIONS


def test_retime_cli_rejects_overwriting_source(tmp_path: Path) -> None:
    source = tmp_path / "漂移字幕.srt"
    source.write_text(CAPTIONS, encoding="utf-8")

    result = _run_retime(source, output=source)

    assert result.returncode == 1
    assert "字幕输出路径不能覆盖导入的原字幕文件" in result.stderr
    assert source.read_text(encoding="utf-8") == CAPTIONS
