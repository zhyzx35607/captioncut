from __future__ import annotations

from pathlib import Path

import pytest

from captioncut import cli
from captioncut.cli import main
from captioncut.subtitles import parse_srt, parse_vtt


def test_bilingual_align_help_describes_required_secondary_and_projection(capsys) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["bilingual-align", "--help"])

    assert exit_info.value.code == 0
    align_help = capsys.readouterr().out
    assert "必填，导入第二语言 SRT 或 VTT" in align_help
    assert "--overlap-output 按正时长重叠将第二语言字幕投影到主字幕时间轴" in align_help
    assert "并导出 SRT 或 VTT" in align_help

    with pytest.raises(SystemExit) as exit_info:
        main(["render", "--help"])

    assert exit_info.value.code == 0
    render_help = capsys.readouterr().out
    assert "可选，导入第二语言 SRT 或 VTT" in render_help


def test_bilingual_align_reports_conflicts_and_refuses_export(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "combined.srt"
    primary.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n主字幕一\n\n"
        "2\n00:00:02,000 --> 00:00:04,000\n主字幕二\n",
        encoding="utf-8",
    )
    secondary.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n第二语言\n",
        encoding="utf-8",
    )
    output.write_text("保留原文件", encoding="utf-8")

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--srt-output",
            str(output),
        ]
    )

    printed = capsys.readouterr()
    assert result == 1
    assert "时间对齐冲突" in printed.out
    assert "主字幕第 1 条与第二语言第 1 条时间不一致" in printed.out
    assert "相关时间范围：0.000–3.000 秒" in printed.out
    assert "主字幕第 2 条当前未匹配第二语言字幕（2.000–4.000 秒）" in printed.out
    assert "已取消合并字幕导出" in printed.err
    assert output.read_text(encoding="utf-8") == "保留原文件"


def test_bilingual_align_exports_when_alignment_has_no_conflicts(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "combined.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    secondary.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--srt-output",
            str(output),
        ]
    )

    assert result == 0
    assert parse_srt(output.read_text(encoding="utf-8"))[0].text == "你好\nHello"
    assert "合并字幕已导出" in capsys.readouterr().out


def test_bilingual_align_exports_overlap_projection_without_alignment_conflicts(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "projected.vtt"
    primary_content = (
        "1\n00:00:01,000 --> 00:00:03,000\n主字幕甲\n\n"
        "2\n00:00:03,200 --> 00:00:04,800\n主字幕乙\n\n"
        "3\n00:00:06,000 --> 00:00:07,200\n未配对的主字幕丙\n"
    )
    secondary_content = (
        "1\n00:00:00,900 --> 00:00:01,500\n辅助甲一\n\n"
        "2\n00:00:01,600 --> 00:00:02,400\n辅助甲二\n\n"
        "3\n00:00:03,000 --> 00:00:03,700\n辅助乙一\n\n"
        "4\n00:00:04,000 --> 00:00:04,900\n辅助乙二\n\n"
        "5\n00:00:05,000 --> 00:00:05,500\n孤立的辅助字幕\n"
    )
    primary.write_text(primary_content, encoding="utf-8")
    secondary.write_text(secondary_content, encoding="utf-8")

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--overlap-output",
            str(output),
        ]
    )

    printed = capsys.readouterr()
    assert result == 0
    assert parse_vtt(output.read_text(encoding="utf-8")) == [
        cli.SubtitleCue(1, 3, "主字幕甲\n辅助甲一\n辅助甲二"),
        cli.SubtitleCue(3.2, 4.8, "主字幕乙\n辅助乙一\n辅助乙二"),
        cli.SubtitleCue(6, 7.2, "未配对的主字幕丙"),
    ]
    assert "重叠配对主字幕：2 条；未匹配主字幕：1 条" in printed.out
    assert "孤立的辅助字幕" not in output.read_text(encoding="utf-8")
    assert primary.read_text(encoding="utf-8") == primary_content
    assert secondary.read_text(encoding="utf-8") == secondary_content


@pytest.mark.parametrize("protected_source", ["primary", "secondary"])
def test_bilingual_align_overlap_export_refuses_to_overwrite_inputs(
    tmp_path: Path, capsys, protected_source: str
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:01,000\n主字幕\n", encoding="utf-8")
    secondary.write_text("1\n00:00:00,100 --> 00:00:00,900\n辅助字幕\n", encoding="utf-8")
    protected_path = primary if protected_source == "primary" else secondary
    original = protected_path.read_text(encoding="utf-8")

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--overlap-output",
            str(protected_path),
        ]
    )

    printed = capsys.readouterr()
    assert result == 1
    assert "重叠投影输出路径不能覆盖导入的原字幕文件" in printed.err
    assert protected_path.read_text(encoding="utf-8") == original


def test_bilingual_align_overlap_export_refuses_hard_link_to_input(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "primary-alias.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:01,000\n主字幕\n", encoding="utf-8")
    secondary.write_text("1\n00:00:00,100 --> 00:00:00,900\n辅助字幕\n", encoding="utf-8")
    output.hardlink_to(primary)
    original = primary.read_text(encoding="utf-8")

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--overlap-output",
            str(output),
        ]
    )

    printed = capsys.readouterr()
    assert result == 1
    assert "重叠投影输出路径不能覆盖导入的原字幕文件" in printed.err
    assert primary.read_text(encoding="utf-8") == original
    assert output.read_text(encoding="utf-8") == original


def test_bilingual_align_reports_single_pair_offset_and_refuses_export(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "combined.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    secondary.write_text("1\n00:00:00,250 --> 00:00:01,750\nHello\n", encoding="utf-8")

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--srt-output",
            str(output),
        ]
    )

    printed = capsys.readouterr()
    assert result == 1
    assert "时间对齐冲突" in printed.out
    assert "主字幕第 1 条与第二语言第 1 条时间不一致" in printed.out
    assert "相关时间范围：0.000–2.000 秒" in printed.out
    assert "已取消合并字幕导出" in printed.err
    assert not output.exists()


def test_bilingual_align_reports_unmatched_zero_overlap_ranges(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
    secondary.write_text(
        "1\n00:00:02,000 --> 00:00:03,000\nHello\n\n"
        "2\n00:00:04,000 --> 00:00:05,000\nGoodbye\n",
        encoding="utf-8",
    )

    result = main(["bilingual-align", str(primary), "--secondary-subtitles", str(secondary)])

    printed = capsys.readouterr()
    assert result == 0
    assert "主字幕第 1 条当前未匹配第二语言字幕（0.000–1.000 秒）" in printed.out
    assert "第二语言第 1 条当前未匹配主字幕（2.000–3.000 秒）" in printed.out
    assert "第二语言第 2 条当前未匹配主字幕（4.000–5.000 秒）" in printed.out


def test_bilingual_align_refuses_export_with_unmatched_entries(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "combined.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
    secondary.write_text("1\n00:00:02,000 --> 00:00:03,000\nHello\n", encoding="utf-8")
    output.write_text("保留原文件", encoding="utf-8")

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--srt-output",
            str(output),
        ]
    )

    printed = capsys.readouterr()
    assert result == 1
    assert "主字幕第 1 条当前未匹配第二语言字幕（0.000–1.000 秒）" in printed.out
    assert "第二语言第 1 条当前未匹配主字幕（2.000–3.000 秒）" in printed.out
    assert "已取消合并字幕导出" in printed.err
    assert output.read_text(encoding="utf-8") == "保留原文件"


def test_bilingual_align_manual_pairing_does_not_hide_timeline_conflicts(
    tmp_path: Path, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "combined.srt"
    primary.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n主字幕一\n\n"
        "2\n00:00:02,050 --> 00:00:03,050\n主字幕二\n",
        encoding="utf-8",
    )
    secondary.write_text(
        "1\n00:00:01,700 --> 00:00:02,200\n第二语言一\n\n"
        "2\n00:00:01,700 --> 00:00:01,950\n第二语言二\n",
        encoding="utf-8",
    )

    result = main(
        [
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--pair",
            "1:2",
            "--pair",
            "2:1",
            "--srt-output",
            str(output),
        ]
    )

    printed = capsys.readouterr()
    assert result == 1
    assert "时间对齐冲突" in printed.out
    assert "未匹配" not in printed.out
    assert "已取消合并字幕导出" in printed.err
    assert not output.exists()


def test_render_bilingual_srt_refuses_timing_conflicts_before_rendering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "output.mp4"
    srt_output = tmp_path / "combined.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    secondary.write_text("1\n00:00:00,250 --> 00:00:01,750\nHello\n", encoding="utf-8")
    output.write_bytes(b"original video")
    srt_output.write_text("保留原文件", encoding="utf-8")

    def unexpected_render(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("存在时间冲突时不应开始渲染")

    monkeypatch.setattr(cli, "render_video", unexpected_render)

    result = main(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "--subtitles",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--pair",
            "1:1",
            "--output",
            str(output),
            "--srt-output",
            str(srt_output),
        ]
    )

    printed = capsys.readouterr()
    assert result == 1
    assert "主字幕第 1 条与第二语言第 1 条时间不一致" in printed.out
    assert "相关时间范围：0.000–2.000 秒" in printed.out
    assert "已取消合并字幕导出" in printed.err
    assert output.read_bytes() == b"original video"
    assert srt_output.read_text(encoding="utf-8") == "保留原文件"


@pytest.mark.parametrize(
    ("mode", "expected_start", "expected_end", "expected_text"),
    [("primary", 0.0, 2.0, "你好"), ("secondary", 0.25, 1.75, "Hello")],
)
def test_render_single_language_srt_allows_differing_track_times(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    expected_start: float,
    expected_end: float,
    expected_text: str,
) -> None:
    primary = tmp_path / "primary.srt"
    secondary = tmp_path / "secondary.srt"
    output = tmp_path / "output.mp4"
    srt_output = tmp_path / "selected.srt"
    primary.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    secondary.write_text("1\n00:00:00,250 --> 00:00:01,750\nHello\n", encoding="utf-8")
    rendered: dict[str, object] = {}

    def capture_render(*args: object, **kwargs: object) -> Path:
        rendered["args"] = args
        return output

    monkeypatch.setattr(cli, "render_video", capture_render)

    result = main(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "--subtitles",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
            "--subtitle-mode",
            mode,
            "--output",
            str(output),
            "--srt-output",
            str(srt_output),
        ]
    )

    assert result == 0
    assert "args" in rendered
    exported = parse_srt(srt_output.read_text(encoding="utf-8"))
    assert len(exported) == 1
    assert exported[0].start == expected_start
    assert exported[0].end == expected_end
    assert exported[0].text == expected_text
