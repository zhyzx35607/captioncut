from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part
            for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", ""))
            if part
        ),
    }
    return subprocess.run(
        [sys.executable, "-m", "captioncut", *arguments],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


@pytest.mark.parametrize(
    ("source_suffix", "source_text", "offset", "output_suffix", "expected_text"),
    [
        (
            ".srt",
            "1\n00:00:01,000 --> 00:00:02,000\n第一条\n\n"
            "2\n00:00:03,000 --> 00:00:04,000\n第二条\n",
            "+0.250",
            ".vtt",
            "WEBVTT\n\n"
            "00:00:01.250 --> 00:00:02.250\n第一条\n\n"
            "00:00:03.250 --> 00:00:04.250\n第二条\n",
        ),
        (
            ".vtt",
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:02.000\n第一条\n\n"
            "00:00:03.000 --> 00:00:04.000\n第二条\n",
            "-0.250",
            ".srt",
            "1\n00:00:00,750 --> 00:00:01,750\n第一条\n\n"
            "2\n00:00:02,750 --> 00:00:03,750\n第二条\n",
        ),
    ],
)
def test_shift_subtitles_cli_shifts_whole_track_and_writes_calibrated_times(
    tmp_path: Path,
    source_suffix: str,
    source_text: str,
    offset: str,
    output_suffix: str,
    expected_text: str,
) -> None:
    source = tmp_path / f"captions{source_suffix}"
    output = tmp_path / f"shifted{output_suffix}"
    source.write_text(source_text, encoding="utf-8")

    result = _run_cli("shift-subtitles", str(source), str(output), "--offset", offset)

    assert result.returncode == 0, result.stderr
    assert "字幕平移完成" in result.stdout
    assert output.read_text(encoding="utf-8") == expected_text
    assert source.read_text(encoding="utf-8") == source_text


def test_shift_subtitles_cli_help_explains_signed_offset_in_chinese() -> None:
    result = _run_cli("shift-subtitles", "--help")

    assert result.returncode == 0, result.stderr
    assert "整体平移" in result.stdout
    assert "正数表示延后、负数表示提前" in result.stdout
    assert "输出字幕" in result.stdout
    assert "完全位于零点之前的字幕将丢弃并报告数量" in result.stdout


@pytest.mark.parametrize("offset", ["0", "-0"])
def test_shift_subtitles_cli_preserves_cues_with_zero_offset(
    tmp_path: Path, offset: str
) -> None:
    source = tmp_path / "原字幕.srt"
    output = tmp_path / "平移字幕.srt"
    source_text = "1\n00:00:01,000 --> 00:00:02,000\n第一行字幕\n第二行字幕\n"
    source.write_text(source_text, encoding="utf-8")

    result = _run_cli("shift-subtitles", str(source), str(output), "--offset", offset)

    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding="utf-8") == source_text
    assert source.read_text(encoding="utf-8") == source_text


@pytest.mark.parametrize("output_alias", ["source", "hardlink"])
def test_shift_subtitles_cli_rejects_overwriting_source(
    tmp_path: Path, output_alias: str
) -> None:
    source = tmp_path / "captions.srt"
    source_text = "1\n00:00:01,000 --> 00:00:02,000\n保留原字幕\n"
    source.write_text(source_text, encoding="utf-8")
    output = source if output_alias == "source" else tmp_path / "linked.srt"
    if output_alias == "hardlink":
        output.hardlink_to(source)

    result = _run_cli("shift-subtitles", str(source), str(output), "--offset", "0.25")

    assert result.returncode == 1
    assert "输出字幕文件不能覆盖输入文件" in result.stderr
    assert source.read_text(encoding="utf-8") == source_text
    assert output.read_text(encoding="utf-8") == source_text


@pytest.mark.parametrize(
    ("suffix", "source_text", "offset", "expected_text"),
    [
        (
            ".srt",
            "1\n00:00:05,000 --> 00:00:06,000\n文件中的第一条\n\n"
            "2\n00:00:01,000 --> 00:00:02,000\n文件中的第二条\n第二行文本\n",
            "+0.125",
            "1\n00:00:05,125 --> 00:00:06,125\n文件中的第一条\n\n"
            "2\n00:00:01,125 --> 00:00:02,125\n文件中的第二条\n第二行文本\n",
        ),
        (
            ".vtt",
            "WEBVTT\n\n"
            "00:00:05.000 --> 00:00:06.000\n文件中的第一条\n\n"
            "00:00:01.000 --> 00:00:02.000\n文件中的第二条\n第二行文本\n",
            "-0.125",
            "WEBVTT\n\n"
            "00:00:04.875 --> 00:00:05.875\n文件中的第一条\n\n"
            "00:00:00.875 --> 00:00:01.875\n文件中的第二条\n第二行文本\n",
        ),
    ],
)
def test_shift_subtitles_cli_preserves_input_order_and_multiline_text(
    tmp_path: Path,
    suffix: str,
    source_text: str,
    offset: str,
    expected_text: str,
) -> None:
    source = tmp_path / f"captions{suffix}"
    output = tmp_path / f"shifted{suffix}"
    source.write_text(source_text, encoding="utf-8")

    result = _run_cli("shift-subtitles", str(source), str(output), "--offset", offset)

    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding="utf-8") == expected_text


def test_shift_subtitles_cli_reports_zero_crossings_and_dropped_cues(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    output = tmp_path / "shifted.srt"
    source_text = (
        "1\n00:00:00,500 --> 00:00:01,000\n完全提前的字幕\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\n跨越零点的字幕\n\n"
        "3\n00:00:02,000 --> 00:00:03,000\n仍在零点后的字幕\n"
    )
    source.write_text(source_text, encoding="utf-8")

    result = _run_cli("shift-subtitles", str(source), str(output), "--offset", "-1.5")

    assert result.returncode == 0, result.stderr
    assert f"输入字幕：{source}" in result.stdout
    assert f"输出字幕：{output}" in result.stdout
    assert "跨越零点并从 0 秒开始：1 条字幕" in result.stdout
    assert "完全位于零点之前并丢弃：1 条字幕" in result.stdout
    assert "第 1 条字幕（丢弃）" in result.stdout
    assert "调整后：0.000–0.500 秒（开始时间截至 0 秒）" in result.stdout
    assert output.read_text(encoding="utf-8") == (
        "1\n00:00:00,000 --> 00:00:00,500\n跨越零点的字幕\n\n"
        "2\n00:00:00,500 --> 00:00:01,500\n仍在零点后的字幕\n"
    )
    assert source.read_text(encoding="utf-8") == source_text


@pytest.mark.parametrize("existing_output", [None, b"existing subtitle output\n"])
def test_shift_subtitles_cli_reports_when_all_cues_are_dropped(
    tmp_path: Path,
    existing_output: bytes | None,
) -> None:
    source = tmp_path / "captions.srt"
    output = tmp_path / "shifted.srt"
    source_text = "1\n00:00:01,000 --> 00:00:02,000\n字幕\n"
    source.write_text(source_text, encoding="utf-8")
    if existing_output is not None:
        output.write_bytes(existing_output)

    result = _run_cli("shift-subtitles", str(source), str(output), "--offset", "-3")

    assert result.returncode == 1
    assert "完全位于零点之前并丢弃：1 条字幕" in result.stdout
    assert "全部 1 条字幕都位于零点之前，未写入输出文件" in result.stderr
    if existing_output is None:
        assert not output.exists()
    else:
        assert output.read_bytes() == existing_output
    assert source.read_text(encoding="utf-8") == source_text
