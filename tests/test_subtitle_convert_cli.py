from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _convert(source: Path, target: Path) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    return subprocess.run(
        [sys.executable, "-m", "captioncut", "subtitle-convert", str(source), "-o", str(target)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


def _convert_batch(
    sources: list[Path], output_dir: Path, target_format: str
) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "subtitle-convert-batch",
            *(str(source) for source in sources),
            "--format",
            target_format,
            "--output-dir",
            str(output_dir),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


def _shift(
    source: Path, target: Path, *options: str
) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "shift-subtitles",
            str(source),
            str(target),
            *options,
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


@pytest.mark.parametrize(
    ("source_name", "source_text", "target_name", "expected_text"),
    [
        (
            "captions.srt",
            "1\n00:00:01,125 --> 00:00:02,500\n第一行\n第二行\n\n"
            "2\n00:00:03,000 --> 00:00:04,250\nGoodbye\n",
            "captions.vtt",
            "WEBVTT\n\n"
            "00:00:01.125 --> 00:00:02.500\n第一行\n第二行\n\n"
            "00:00:03.000 --> 00:00:04.250\nGoodbye\n",
        ),
        (
            "captions.vtt",
            "WEBVTT\n\n"
            "cue-1\n00:00:01.125 --> 00:00:02.500\n第一行\n第二行\n\n"
            "00:00:03.000 --> 00:00:04.250\nGoodbye\n",
            "captions.srt",
            "1\n00:00:01,125 --> 00:00:02,500\n第一行\n第二行\n\n"
            "2\n00:00:03,000 --> 00:00:04,250\nGoodbye\n",
        ),
    ],
)
def test_subtitle_convert_cli_converts_both_directions(
    tmp_path: Path, source_name: str, source_text: str, target_name: str, expected_text: str
) -> None:
    source = tmp_path / source_name
    target = tmp_path / target_name
    source.write_text(source_text, encoding="utf-8")

    result = _convert(source, target)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert target.read_text(encoding="utf-8") == expected_text
    assert source.read_text(encoding="utf-8") == source_text


def test_subtitle_convert_cli_rejects_same_format_without_changing_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    source_text = "1\n00:00:00,000 --> 00:00:01,000\n字幕\n"
    source.write_text(source_text, encoding="utf-8")

    result = _convert(source, tmp_path / "copy.srt")

    assert result.returncode == 1
    assert "错误：" in result.stderr
    assert not (tmp_path / "copy.srt").exists()
    assert source.read_text(encoding="utf-8") == source_text


def test_subtitle_convert_cli_rejects_source_overwrite_without_changing_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    output_alias = tmp_path / "captions.vtt"
    source_text = "1\n00:00:00,000 --> 00:00:01,000\n字幕\n"
    source.write_text(source_text, encoding="utf-8")
    output_alias.symlink_to(source)

    result = _convert(source, output_alias)

    assert result.returncode == 1
    assert "输出字幕文件不能覆盖输入文件" in result.stderr
    assert source.read_text(encoding="utf-8") == source_text


def test_subtitle_convert_batch_cli_converts_inputs_to_target_format(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.srt"
    second = tmp_path / "second.srt"
    output_dir = tmp_path / "converted"
    first_text = "1\n00:00:01,000 --> 00:00:02,000\n第一条\n"
    second_text = "1\n00:00:03,000 --> 00:00:04,000\n第二条\n"
    first.write_text(first_text, encoding="utf-8")
    second.write_text(second_text, encoding="utf-8")

    result = _convert_batch([first, second], output_dir, "vtt")

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert result.stdout.splitlines() == [
        f"字幕格式转换完成：{first} → {output_dir / 'first.vtt'}",
        f"字幕格式转换完成：{second} → {output_dir / 'second.vtt'}",
    ]
    assert (output_dir / "first.vtt").read_text(encoding="utf-8") == (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n第一条\n"
    )
    assert (output_dir / "second.vtt").read_text(encoding="utf-8") == (
        "WEBVTT\n\n00:00:03.000 --> 00:00:04.000\n第二条\n"
    )
    assert first.read_text(encoding="utf-8") == first_text
    assert second.read_text(encoding="utf-8") == second_text


def test_subtitle_convert_batch_cli_rejects_same_target_format_in_chinese(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text("1\n00:00:00,000 --> 00:00:01,000\n字幕\n", encoding="utf-8")
    output_dir = tmp_path / "converted"

    result = _convert_batch([source], output_dir, "srt")

    assert result.returncode == 1
    assert "错误：" in result.stderr
    assert "无法转换为相同格式" in result.stderr
    assert not output_dir.exists()


SOURCE_SRT = (
    "1\n00:00:01,000 --> 00:00:02,000\n第一条\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\n第二条\n\n"
    "3\n00:00:05,000 --> 00:00:06,000\n第三条\n"
)


def test_shift_subtitles_cli_preview_only_reports_each_cue_without_writing(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    target = tmp_path / "preview.srt"
    source.write_text(SOURCE_SRT, encoding="utf-8")

    result = _shift(source, target, "--delay-ms", "250", "--cue-range", "2:2", "--preview-only")

    assert result.returncode == 0, result.stderr
    assert "第 1 条字幕（保持不变）" in result.stdout
    assert "调整前：1.000–2.000 秒\n调整后：1.000–2.000 秒" in result.stdout
    assert "第 2 条字幕（平移）" in result.stdout
    assert "调整前：3.000–4.000 秒\n调整后：3.250–4.250 秒" in result.stdout
    assert "第 3 条字幕（保持不变）" in result.stdout
    assert "调整前：5.000–6.000 秒\n调整后：5.000–6.000 秒" in result.stdout
    assert "仅预览，未写入" in result.stdout
    assert not target.exists()
    assert source.read_text(encoding="utf-8") == SOURCE_SRT


def test_shift_subtitles_cli_exports_selected_range_and_preserves_other_cues(
    tmp_path: Path,
) -> None:
    source = tmp_path / "captions.srt"
    target = tmp_path / "shifted.srt"
    source.write_text(SOURCE_SRT, encoding="utf-8")

    result = _shift(source, target, "--advance-ms", "500", "--cue-range", "2:2")

    assert result.returncode == 0, result.stderr
    assert "字幕平移完成" in result.stdout
    assert target.read_text(encoding="utf-8") == (
        "1\n00:00:01,000 --> 00:00:02,000\n第一条\n\n"
        "2\n00:00:02,500 --> 00:00:03,500\n第二条\n\n"
        "3\n00:00:05,000 --> 00:00:06,000\n第三条\n"
    )
    assert source.read_text(encoding="utf-8") == SOURCE_SRT


def test_shift_subtitles_cli_rejects_range_beyond_cue_count(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    target = tmp_path / "shifted.srt"
    source.write_text(SOURCE_SRT, encoding="utf-8")

    result = _shift(source, target, "--offset", "1", "--cue-range", "2:4")

    assert result.returncode == 1
    assert "字幕范围超出文件内容" in result.stderr
    assert not target.exists()
    assert source.read_text(encoding="utf-8") == SOURCE_SRT


def test_shift_subtitles_cli_rejects_output_alias_of_input(tmp_path: Path) -> None:
    source = tmp_path / "captions.srt"
    output_alias = tmp_path / "captions.vtt"
    source.write_text(SOURCE_SRT, encoding="utf-8")
    output_alias.symlink_to(source)

    result = _shift(source, output_alias, "--offset", "1")

    assert result.returncode == 1
    assert "输出字幕文件不能覆盖输入文件" in result.stderr
    assert source.read_text(encoding="utf-8") == SOURCE_SRT


def test_shift_subtitles_cli_supports_webvtt(tmp_path: Path) -> None:
    source = tmp_path / "captions.vtt"
    target = tmp_path / "shifted.vtt"
    source_text = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n"
    source.write_text(source_text, encoding="utf-8")

    result = _shift(source, target, "--delay-ms", "250")

    assert result.returncode == 0, result.stderr
    assert target.read_text(encoding="utf-8") == (
        "WEBVTT\n\n00:00:01.250 --> 00:00:02.250\nHello\n"
    )
    assert source.read_text(encoding="utf-8") == source_text
