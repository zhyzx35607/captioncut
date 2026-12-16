from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from captioncut.subtitles import parse_srt, parse_vtt

ROOT = Path(__file__).resolve().parents[1]


def test_retime_cli_exports_mapped_subtitles_without_overwriting_source(tmp_path: Path) -> None:
    source = tmp_path / "漂移字幕.srt"
    output = tmp_path / "调整后.srt"
    original = (
        "1\n00:00:02,000 --> 00:00:03,000\n开头对白\n\n"
        "2\n00:00:07,000 --> 00:00:08,000\n中间对白\n\n"
        "3\n00:00:12,000 --> 00:00:13,000\n结尾对白\n"
    )
    source.write_text(original, encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "2",
            "--target-a",
            "3",
            "--source-b",
            "12",
            "--target-b",
            "15",
            "--output",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    result = parse_srt(output.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end) for cue in result] == [
        (3.0, 4.2),
        (9.0, 10.2),
        (15.0, 16.2),
    ]
    assert source.read_text(encoding="utf-8") == original


def test_retime_cli_reads_and_writes_vtt(tmp_path: Path) -> None:
    source = tmp_path / "drift.vtt"
    output = tmp_path / "retimed.vtt"
    original = (
        "WEBVTT\n\n"
        "00:00:02.000 --> 00:00:03.000\nOpening line\n\n"
        "00:00:12.000 --> 00:00:13.000\nClosing line\n"
    )
    source.write_text(original, encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "2",
            "--target-a",
            "3",
            "--source-b",
            "12",
            "--target-b",
            "15",
            "-o",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    result = parse_vtt(output.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end) for cue in result] == [(3.0, 4.2), (15.0, 16.2)]
    assert source.read_text(encoding="utf-8") == original


def test_retime_cli_rejects_output_that_is_the_source_file(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    original = "1\n00:00:02,000 --> 00:00:03,000\n对白\n"
    source.write_text(original, encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "2",
            "--target-a",
            "3",
            "--source-b",
            "12",
            "--target-b",
            "15",
            "-o",
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    assert result.returncode == 1
    assert "字幕输出路径不能覆盖导入的原字幕文件" in result.stderr
    assert source.read_text(encoding="utf-8") == original


def test_retime_cli_reports_invalid_anchor_order_in_chinese(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    output = tmp_path / "retimed.srt"
    source.write_text("1\n00:00:02,000 --> 00:00:03,000\n对白\n", encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "12",
            "--target-a",
            "3",
            "--source-b",
            "2",
            "--target-b",
            "15",
            "-o",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    assert result.returncode == 1
    assert "字幕对齐点必须按时间递增" in result.stderr
    assert not output.exists()


def test_retime_cli_rejects_non_finite_time_in_chinese(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    output = tmp_path / "retimed.srt"
    source.write_text("1\n00:00:02,000 --> 00:00:03,000\n对白\n", encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "2",
            "--target-a",
            "nan",
            "--source-b",
            "12",
            "--target-b",
            "15",
            "-o",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    assert result.returncode == 2
    assert "对齐时间必须是大于或等于 0 的有限数值（秒）" in result.stderr
    assert not output.exists()


def test_retime_cli_rejects_unsupported_input_extension(tmp_path: Path) -> None:
    source = tmp_path / "captions.txt"
    output = tmp_path / "retimed.srt"
    source.write_text("1\n00:00:02,000 --> 00:00:03,000\n对白\n", encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "2",
            "--target-a",
            "3",
            "--source-b",
            "12",
            "--target-b",
            "15",
            "-o",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    assert result.returncode == 1
    assert "输入字幕格式暂不支持" in result.stderr
    assert not output.exists()


def test_retime_cli_rejects_unsupported_output_extension(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    output = tmp_path / "retimed.txt"
    source.write_text("1\n00:00:02,000 --> 00:00:03,000\n对白\n", encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "retime",
            str(source),
            "--source-a",
            "2",
            "--target-a",
            "3",
            "--source-b",
            "12",
            "--target-b",
            "15",
            "-o",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )

    assert result.returncode == 1
    assert "输出字幕格式暂不支持" in result.stderr
    assert not output.exists()
