from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.subtitles import SubtitleCue, parse_srt, serialize_srt
from captioncut.subtitles.excerpt import excerpt_cues, parse_excerpt_time

ROOT = Path(__file__).resolve().parents[1]


def _run_excerpt(*arguments: str | Path) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
    }
    return subprocess.run(
        [sys.executable, "-m", "captioncut", "subtitle-excerpt", *map(str, arguments)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
        check=False,
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0.0),
        (60.125, 60.125),
        ("60.125", 60.125),
        (" 60.125 ", 60.125),
        ("00:01:00,125", 60.125),
        ("00:01:00.125", 60.125),
        ("100:00:00,001", 360000.001),
    ],
)
def test_parse_excerpt_time_accepts_seconds_and_srt_timecodes(value: object, expected: float) -> None:
    assert parse_excerpt_time(value, "开始时间") == expected


@pytest.mark.parametrize(
    "value",
    [
        True,
        False,
        None,
        [],
        {},
        "",
        " ",
        "not-a-time",
        "true",
        -1,
        "-0.001",
        float("nan"),
        float("inf"),
        float("-inf"),
        "NaN",
        "Infinity",
        "1e999",
        "00:60:00,000",
        "00:00:60,000",
        "00:00:01,00",
        "00:00:01",
        "-01:00:00,000",
        10**400,
    ],
)
def test_parse_excerpt_time_rejects_invalid_values_with_field_label(value: object) -> None:
    with pytest.raises(ValueError, match="开始时间.*非负有限秒数.*SRT 时间码"):
        parse_excerpt_time(value, "开始时间")


def test_excerpt_cues_clips_rebases_preserves_order_and_does_not_mutate_source() -> None:
    source = [
        SubtitleCue(5, 6, "只接触起点"),
        SubtitleCue(5.125, 6.25, "跨过起点\n第二行"),
        SubtitleCue(8.75, 10, "跨过终点"),
        SubtitleCue(7.125, 8.5, "保留原有顺序"),
        SubtitleCue(9, 10, "只接触终点"),
    ]
    original = [(cue.start, cue.end, cue.text) for cue in source]

    excerpted = excerpt_cues(iter(source), 6, 9)

    assert excerpted == [
        SubtitleCue(0, 0.25, "跨过起点\n第二行"),
        SubtitleCue(2.75, 3, "跨过终点"),
        SubtitleCue(1.125, 2.5, "保留原有顺序"),
    ]
    assert [(cue.start, cue.end, cue.text) for cue in source] == original
    assert all(excerpt is not original_cue for excerpt in excerpted for original_cue in source)


def test_excerpt_cues_keeps_initial_silence_relative_to_requested_start() -> None:
    assert excerpt_cues([SubtitleCue(61, 62, "字幕")], 60, 70) == [
        SubtitleCue(1, 2, "字幕")
    ]


@pytest.mark.parametrize(
    ("start", "end"),
    [("60.123", "60.126"), ("00:01:00,123", "00:01:00,126")],
)
def test_excerpt_cues_preserves_millisecond_edges_after_rebasing(start: str, end: str) -> None:
    source = parse_srt(
        "8\n00:01:00,122 --> 00:01:00,123\n起点边界\n\n"
        "15\n00:01:00,122 --> 00:01:00,124\n左侧一毫秒\n保留第二行\n\n"
        "21\n00:01:00,124 --> 00:01:00,125\n中间一毫秒\n\n"
        "99\n00:01:00,125 --> 00:01:00,127\n右侧一毫秒\n\n"
        "108\n00:01:00,126 --> 00:01:00,127\n终点边界\n"
    )

    excerpted = excerpt_cues(
        source, parse_excerpt_time(start, "开始时间"), parse_excerpt_time(end, "结束时间")
    )

    assert serialize_srt(excerpted) == (
        "1\n00:00:00,000 --> 00:00:00,001\n左侧一毫秒\n保留第二行\n\n"
        "2\n00:00:00,001 --> 00:00:00,002\n中间一毫秒\n\n"
        "3\n00:00:00,002 --> 00:00:00,003\n右侧一毫秒\n"
    )


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (2, 2),
        (3, 2),
        (-1, 2),
        (0, -1),
        (float("nan"), 2),
        (0, float("inf")),
        (True, 2),
        (0, False),
        (None, 2),
        (0, None),
    ],
)
def test_excerpt_cues_rejects_invalid_windows(start: object, end: object) -> None:
    with pytest.raises(ValueError):
        excerpt_cues([SubtitleCue(0, 4, "字幕")], start, end)


@pytest.mark.parametrize(
    "cues",
    [[], [SubtitleCue(0, 1, "起点边界"), SubtitleCue(2, 3, "终点边界")]],
)
def test_excerpt_cues_rejects_empty_or_boundary_only_intersection(cues: list[SubtitleCue]) -> None:
    with pytest.raises(ValueError, match="没有具有正时长交集的字幕"):
        excerpt_cues(cues, 1, 2)


def test_excerpt_cli_help_registers_chinese_options() -> None:
    result = _run_excerpt("--help")

    assert result.returncode == 0
    assert "--start" in result.stdout
    assert "--end" in result.stdout
    assert "--output" in result.stdout
    assert "输出时间轴归零" in result.stdout
    assert "00:01:00,000" in result.stdout


@pytest.mark.parametrize(
    ("start", "end"),
    [("00:01:00,000", "00:01:10,000"), ("60", "70"), ("60", "00:01:10,000")],
)
def test_excerpt_cli_exports_renumbered_multiline_srt_and_preserves_input(
    tmp_path: Path, start: str, end: str
) -> None:
    source = tmp_path / "captions.SRT"
    source_text = (
        "2\n00:00:59,000 --> 00:01:00,000\n起点边界\n\n"
        "9\n00:00:59,250 --> 00:01:01,125\n第一行\n第二行\n\n"
        "30\n00:01:03,500 --> 00:01:05,000\n片段中间\n\n"
        "44\n00:01:09,250 --> 00:01:11,000\n跨过终点\n\n"
        "98\n00:01:10,000 --> 00:01:12,000\n终点边界\n"
    )
    source.write_text(source_text, encoding="utf-8-sig")
    source_bytes = source.read_bytes()
    output = tmp_path / "nested" / "excerpt.srt"

    result = _run_excerpt(source, "--start", start, "--end", end, "--output", output)

    assert result.returncode == 0, result.stderr
    expected = [
        SubtitleCue(0, 1.125, "第一行\n第二行"),
        SubtitleCue(3.5, 5, "片段中间"),
        SubtitleCue(9.25, 10, "跨过终点"),
    ]
    assert output.read_text(encoding="utf-8") == serialize_srt(expected)
    assert parse_srt(output.read_text(encoding="utf-8")) == expected
    assert not output.read_bytes().startswith(b"\xef\xbb\xbf")
    assert source.read_bytes() == source_bytes
    assert "3 条字幕" in result.stdout
    assert "片段时长 10.000 秒" in result.stdout


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("-1", "2"),
        ("0", "-1"),
        ("2", "2"),
        ("3", "2"),
        ("nan", "2"),
        ("0", "inf"),
        ("00:00:60,000", "70"),
        ("", "2"),
        ("true", "2"),
    ],
)
def test_excerpt_cli_rejects_invalid_times_without_creating_output(
    tmp_path: Path, start: str, end: str
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text("1\n00:00:00,000 --> 00:00:04,000\n字幕\n", encoding="utf-8")
    output = tmp_path / "nested" / "excerpt.srt"

    result = _run_excerpt(source, "--start", start, "--end", end, "-o", output)

    assert result.returncode != 0
    assert "时间" in result.stderr
    assert not output.parent.exists()


@pytest.mark.parametrize(
    "content",
    [
        "",
        "1\n00:00:00,000 --> 00:00:01,000\n起点边界\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\n终点边界\n",
    ],
)
def test_excerpt_cli_rejects_no_intersection_without_creating_output(
    tmp_path: Path, content: str
) -> None:
    source = tmp_path / "captions.srt"
    source.write_text(content, encoding="utf-8")
    output = tmp_path / "nested" / "excerpt.srt"

    result = _run_excerpt(source, "--start", "1", "--end", "2", "-o", output)

    assert result.returncode == 1
    assert "没有具有正时长交集的字幕" in result.stderr
    assert not output.parent.exists()


@pytest.mark.parametrize("alias_type", ["same", "symlink", "hardlink", "parent-symlink"])
def test_excerpt_cli_refuses_source_and_alias_overwrites(tmp_path: Path, alias_type: str) -> None:
    source = tmp_path / "captions.srt"
    source_text = "1\n00:00:00,000 --> 00:00:04,000\n原始字幕\n"
    source.write_text(source_text, encoding="utf-8")
    output = source if alias_type == "same" else tmp_path / "alias.srt"
    if alias_type == "symlink":
        output.symlink_to(source)
    elif alias_type == "hardlink":
        output.hardlink_to(source)
    elif alias_type == "parent-symlink":
        alias_directory = tmp_path / "alias-dir"
        alias_directory.symlink_to(tmp_path, target_is_directory=True)
        output = alias_directory / source.name

    result = _run_excerpt(source, "--start", "1", "--end", "2", "-o", output)

    assert result.returncode == 1
    assert "不能覆盖输入字幕文件" in result.stderr
    assert source.read_text(encoding="utf-8") == source_text


@pytest.mark.parametrize("existing_type", ["file", "directory", "broken-symlink"])
def test_excerpt_cli_refuses_existing_outputs(tmp_path: Path, existing_type: str) -> None:
    source = tmp_path / "captions.srt"
    source.write_text("1\n00:00:00,000 --> 00:00:04,000\n原始字幕\n", encoding="utf-8")
    output = tmp_path / "excerpt.srt"
    if existing_type == "file":
        output.write_text("保留已有内容", encoding="utf-8")
    elif existing_type == "directory":
        output.mkdir()
    else:
        output.symlink_to(tmp_path / "missing.srt")

    result = _run_excerpt(source, "--start", "1", "--end", "2", "-o", output)

    assert result.returncode == 1
    assert "输出文件已存在" in result.stderr
    if existing_type == "file":
        assert output.read_text(encoding="utf-8") == "保留已有内容"
    elif existing_type == "directory":
        assert output.is_dir()
    else:
        assert output.is_symlink()
        assert not output.exists()


@pytest.mark.parametrize(
    ("source_name", "output_name", "message"),
    [("captions.vtt", "excerpt.srt", "输入字幕"), ("captions.srt", "excerpt.vtt", "输出字幕")],
)
def test_excerpt_cli_requires_srt_paths(
    tmp_path: Path, source_name: str, output_name: str, message: str
) -> None:
    source = tmp_path / source_name
    source.write_text("1\n00:00:00,000 --> 00:00:04,000\n字幕\n", encoding="utf-8")
    output = tmp_path / "nested" / output_name

    result = _run_excerpt(source, "--start", "1", "--end", "2", "-o", output)

    assert result.returncode == 1
    assert f"{message}必须是 .srt 文件" in result.stderr
    assert not output.parent.exists()


@pytest.mark.parametrize("content", [b"not an SRT", b"\xff\xfeinvalid UTF-8"])
def test_excerpt_cli_reports_invalid_subtitles_without_creating_output(
    tmp_path: Path, content: bytes
) -> None:
    source = tmp_path / "captions.srt"
    source.write_bytes(content)
    output = tmp_path / "nested" / "excerpt.srt"

    result = _run_excerpt(source, "--start", "1", "--end", "2", "-o", output)

    assert result.returncode == 1
    assert "SRT 字幕" in result.stderr
    assert "Traceback" not in result.stderr
    assert not output.parent.exists()
