from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut.subtitles import parse_srt, parse_vtt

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
        check=False,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=environment,
    )


def _run_retime(
    source: Path,
    output: Path | None,
    anchors: tuple[str, str, str, str] = ("10", "12", "110", "122"),
    *,
    preview_only: bool = False,
) -> subprocess.CompletedProcess[str]:
    arguments = [
        "retime",
        str(source),
        f"--source-a={anchors[0]}",
        f"--target-a={anchors[1]}",
        f"--source-b={anchors[2]}",
        f"--target-b={anchors[3]}",
    ]
    if output is not None:
        arguments.extend(("--output", str(output)))
    if preview_only:
        arguments.append("--preview-only")
    return _run_cli(*arguments)


def test_retime_cli_exports_mapped_subtitles_without_overwriting_source(tmp_path: Path) -> None:
    source = tmp_path / "漂移字幕.srt"
    output = tmp_path / "调整后.srt"
    original = (
        "1\n00:00:02,000 --> 00:00:03,000\n开头对白\n\n"
        "2\n00:00:07,000 --> 00:00:08,000\n中间对白\n\n"
        "3\n00:00:12,000 --> 00:00:13,000\n结尾对白\n"
    )
    original_bytes = original.replace("\n", "\r\n").encode("utf-8-sig")
    source.write_bytes(original_bytes)

    result = _run_retime(source, output, ("2", "3", "12", "15"))

    assert result.returncode == 0, result.stderr
    cues = parse_srt(output.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end) for cue in cues] == [
        (3.0, 4.2),
        (9.0, 10.2),
        (15.0, 16.2),
    ]
    assert "锚点 A（原字幕 → 视频）：2.000 秒 → 3.000 秒" in result.stdout
    assert "锚点 B（原字幕 → 视频）：12.000 秒 → 15.000 秒" in result.stdout
    assert "线性倍率：1.200000 倍" in result.stdout
    assert "锚点偏移（视频 − 原字幕）：A +1.000 秒，B +3.000 秒（变化 +2.000 秒）" in result.stdout
    assert "整轨跨度：2.000–13.000 秒（11.000 秒） → 3.000–16.200 秒（13.200 秒）" in result.stdout
    assert "调整后的字幕已导出" in result.stdout
    assert source.read_bytes() == original_bytes


def test_retime_cli_is_registered_and_documents_calibration_in_chinese() -> None:
    top_level = _run_cli("--help")
    result = _run_cli("retime", "--help")

    assert top_level.returncode == 0, top_level.stderr
    assert "retime" in top_level.stdout
    assert "用双锚点校准整轨字幕时间" in top_level.stdout
    assert result.returncode == 0, result.stderr
    assert "双锚点线性校准" in result.stdout
    assert "两锚点映射及整轨跨度变化" in result.stdout
    assert "全部时间单位为秒" in result.stdout
    assert "非负、有限且分别严格递增" in result.stdout
    assert "非法区间，均拒绝导出，不裁切或丢弃" in result.stdout
    assert "按扩展名选择格式，不能覆盖原字幕" in result.stdout
    assert "--preview-only" in result.stdout
    assert "原字幕 10/110 秒 → 视频 12/122 秒" in result.stdout
    assert "--source-a 10 --target-a 12 --source-b 110 --target-b 122" in result.stdout
    assert "位置参数:" in result.stdout
    assert "选项:" in result.stdout
    assert "显示此帮助信息并退出" in result.stdout
    assert "show this help message" not in result.stdout


@pytest.mark.parametrize(
    ("source_suffix", "output_suffix"),
    [(".srt", ".vtt"), (".vtt", ".srt"), (".vtt", ".vtt")],
)
def test_retime_cli_calibrates_sample_anchors_and_supports_both_formats(
    tmp_path: Path, source_suffix: str, output_suffix: str
) -> None:
    source = tmp_path / f"原字幕{source_suffix}"
    output = tmp_path / "导出" / f"校准后{output_suffix}"
    if source_suffix == ".srt":
        original = (
            "1\n00:00:10,000 --> 00:00:11,000\n锚点 A\n\n"
            "2\n00:01:00,000 --> 00:01:01,000\n中间对白\n第二行\n\n"
            "3\n00:01:50,000 --> 00:01:51,000\n锚点 B\n"
        )
    else:
        original = (
            "WEBVTT\n\n"
            "00:00:10.000 --> 00:00:11.000\n锚点 A\n\n"
            "00:01:00.000 --> 00:01:01.000\n中间对白\n第二行\n\n"
            "00:01:50.000 --> 00:01:51.000\n锚点 B\n"
        )
    original_bytes = original.replace("\n", "\r\n").encode("utf-8-sig")
    source.write_bytes(original_bytes)

    result = _run_retime(source, output)

    assert result.returncode == 0, result.stderr
    parser = parse_vtt if output_suffix == ".vtt" else parse_srt
    cues = parser(output.read_text(encoding="utf-8"))
    assert [(cue.start, cue.end, cue.text) for cue in cues] == [
        (12.0, 13.1, "锚点 A"),
        (67.0, 68.1, "中间对白\n第二行"),
        (122.0, 123.1, "锚点 B"),
    ]
    assert "锚点 A（原字幕 → 视频）：10.000 秒 → 12.000 秒" in result.stdout
    assert "锚点 B（原字幕 → 视频）：110.000 秒 → 122.000 秒" in result.stdout
    assert "线性倍率：1.100000 倍" in result.stdout
    assert "锚点偏移（视频 − 原字幕）：A +2.000 秒，B +12.000 秒（变化 +10.000 秒）" in result.stdout
    assert "整轨跨度：10.000–111.000 秒（101.000 秒） → 12.000–123.100 秒（111.100 秒）" in result.stdout
    assert source.read_bytes() == original_bytes


def test_retime_cli_preview_only_reports_same_summary_without_writing(tmp_path: Path) -> None:
    source = tmp_path / "原字幕.srt"
    original = (
        "1\r\n00:00:10,000 --> 00:00:11,000\r\n锚点 A\r\n\r\n"
        "2\r\n00:01:50,000 --> 00:01:51,000\r\n锚点 B\r\n"
    ).encode("utf-8-sig")
    source.write_bytes(original)

    result = _run_retime(source, None, preview_only=True)

    assert result.returncode == 0, result.stderr
    assert "锚点 A（原字幕 → 视频）：10.000 秒 → 12.000 秒" in result.stdout
    assert "锚点 B（原字幕 → 视频）：110.000 秒 → 122.000 秒" in result.stdout
    assert "线性倍率：1.100000 倍" in result.stdout
    assert "锚点偏移（视频 − 原字幕）：A +2.000 秒，B +12.000 秒（变化 +10.000 秒）" in result.stdout
    assert "整轨跨度：10.000–111.000 秒（101.000 秒） → 12.000–123.100 秒（111.100 秒）" in result.stdout
    assert "仅预览，未写入输出文件" in result.stdout
    assert "调整后的字幕已导出" not in result.stdout
    assert source.read_bytes() == original
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("preview_only", [False, True])
def test_retime_cli_reports_small_drift_over_long_duration(
    tmp_path: Path, preview_only: bool
) -> None:
    source = tmp_path / "长字幕.srt"
    output = tmp_path / "校准后.srt"
    original = (
        "1\r\n00:00:10,000 --> 00:00:11,000\r\n开头对白\r\n\r\n"
        "2\r\n02:00:10,000 --> 02:00:11,000\r\n结尾对白\r\n"
    ).encode("utf-8-sig")
    source.write_bytes(original)

    result = _run_retime(
        source,
        None if preview_only else output,
        ("10", "10", "7210", "7210.72"),
        preview_only=preview_only,
    )

    assert result.returncode == 0, result.stderr
    assert "线性倍率：1.000100 倍" in result.stdout
    assert "锚点 B（原字幕 → 视频）：7210.000 秒 → 7210.720 秒" in result.stdout
    assert "锚点偏移（视频 − 原字幕）：A +0.000 秒，B +0.720 秒（变化 +0.720 秒）" in result.stdout
    assert source.read_bytes() == original
    if preview_only:
        assert not output.exists()
        assert list(tmp_path.iterdir()) == [source]
    else:
        cues = parse_srt(output.read_text(encoding="utf-8"))
        assert [(cue.start, cue.end) for cue in cues] == [
            (10.0, 11.0),
            (7210.72, 7211.72),
        ]


def test_retime_cli_requires_output_unless_previewing_and_preview_rejects_output(tmp_path: Path) -> None:
    source = tmp_path / "原字幕.srt"
    source.write_text("1\n00:00:10,000 --> 00:00:11,000\n对白\n", encoding="utf-8")
    output = tmp_path / "校准后.srt"

    missing_output = _run_retime(source, None)
    preview_with_output = _run_retime(source, output, preview_only=True)

    assert missing_output.returncode == 1
    assert "导出字幕时必须指定 -o/--output" in missing_output.stderr
    assert preview_with_output.returncode == 1
    assert "--preview-only 不能与 -o/--output 同时使用" in preview_with_output.stderr
    assert not output.exists()


def test_retime_cli_rejects_empty_subtitles_without_creating_output(tmp_path: Path) -> None:
    source = tmp_path / "空字幕.srt"
    source.write_text("", encoding="utf-8")
    output = tmp_path / "未创建目录" / "校准后.srt"

    result = _run_retime(source, output)

    assert result.returncode == 1
    assert "字幕文件没有可用的字幕内容" in result.stderr
    assert result.stdout == ""
    assert not output.parent.exists()


@pytest.mark.parametrize("output_alias", ["source", "symlink", "hardlink"])
def test_retime_cli_rejects_overwriting_source_or_file_alias(
    tmp_path: Path, output_alias: str
) -> None:
    source = tmp_path / "原字幕.srt"
    original = "1\r\n00:00:10,000 --> 00:00:11,000\r\n保留原字幕\r\n".encode("utf-8-sig")
    source.write_bytes(original)
    output = source if output_alias == "source" else tmp_path / "别名.srt"
    if output_alias == "symlink":
        output.symlink_to(source)
    elif output_alias == "hardlink":
        output.hardlink_to(source)

    result = _run_retime(source, output)

    assert result.returncode == 1
    assert "字幕输出路径不能覆盖导入的原字幕文件" in result.stderr
    assert "调整后的字幕已导出" not in result.stdout
    assert source.read_bytes() == original
    assert output.read_bytes() == original


@pytest.mark.parametrize(
    ("anchors", "message"),
    [
        (("10", "12", "10", "122"), "原字幕的两个对齐点不能相同"),
        (("110", "12", "10", "122"), "字幕对齐点"),
        (("-1", "12", "110", "122"), "原字幕锚点时间不能小于 0"),
        (("10", "12", "110", "12"), "视频的两个目标时间不能相同"),
        (("10", "122", "110", "12"), "视频目标时间顺序与原字幕相反"),
        (("10", "-1", "110", "122"), "视频锚点时间不能小于 0"),
        (("nan", "12", "110", "122"), "有限数值"),
        (("10", "12", "inf", "122"), "有限数值"),
        (("10", "12", "110", "-inf"), "有限数值"),
    ],
)
def test_retime_cli_rejects_invalid_anchors_without_writing(
    tmp_path: Path, anchors: tuple[str, str, str, str], message: str
) -> None:
    source = tmp_path / "原字幕.srt"
    original = "1\r\n00:00:10,000 --> 00:00:11,000\r\n保留原字幕\r\n".encode("utf-8-sig")
    source.write_bytes(original)
    output = tmp_path / "未创建目录" / "校准后.srt"

    result = _run_retime(source, output, anchors)

    assert result.returncode == 1
    assert "错误：" in result.stderr
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert result.stdout == ""
    assert source.read_bytes() == original
    assert not output.parent.exists()


@pytest.mark.parametrize("end", ["00:00:10,000", "00:00:09,000"])
def test_retime_cli_rejects_invalid_source_interval_without_writing(
    tmp_path: Path, end: str
) -> None:
    source = tmp_path / "非法区间.srt"
    original = f"1\r\n00:00:10,000 --> {end}\r\n保留原字幕\r\n".encode("utf-8-sig")
    source.write_bytes(original)
    output = tmp_path / "校准后.srt"

    result = _run_retime(source, output)

    assert result.returncode == 1
    assert "错误：字幕结束时间必须大于开始时间" in result.stderr
    assert result.stdout == ""
    assert source.read_bytes() == original
    assert not output.exists()


@pytest.mark.parametrize(
    ("start", "end"),
    [("00:00:00,000", "00:00:00,500"), ("00:00:01,500", "00:00:02,500")],
)
def test_retime_cli_rejects_negative_mapped_start_without_trimming_or_dropping(
    tmp_path: Path, start: str, end: str
) -> None:
    source = tmp_path / "原字幕.srt"
    original = f"1\r\n{start} --> {end}\r\n保留原字幕\r\n".encode("utf-8-sig")
    source.write_bytes(original)
    output = tmp_path / "校准后.srt"

    result = _run_retime(source, output, ("2", "0", "12", "10"))

    assert result.returncode == 1
    assert "错误：" in result.stderr
    assert "第 1 条字幕校正后开始时间不能小于 0" in result.stderr
    assert "Traceback" not in result.stderr
    assert result.stdout == ""
    assert source.read_bytes() == original
    assert not output.exists()


def test_retime_cli_leaves_existing_output_intact_when_calibration_is_invalid(
    tmp_path: Path,
) -> None:
    source = tmp_path / "原字幕.srt"
    original = "1\r\n00:00:01,500 --> 00:00:02,500\r\n保留原字幕\r\n".encode("utf-8-sig")
    source.write_bytes(original)
    output = tmp_path / "校准后.srt"
    existing = "已有导出结果，校准失败时不能改写。".encode("utf-8")
    output.write_bytes(existing)

    result = _run_retime(source, output, ("2", "0", "12", "10"))

    assert result.returncode == 1
    assert "错误：" in result.stderr
    assert source.read_bytes() == original
    assert output.read_bytes() == existing
