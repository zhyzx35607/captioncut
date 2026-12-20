"""字幕精华合集命令行的真实导出验证。"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import captioncut.cli as cli
from captioncut.cli import main
from captioncut.subtitles import read_srt


def test_highlight_reel_cli_help_explains_single_and_repeated_selection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as help_result:
        main(["highlight-reel", "--help"])

    assert help_result.value.code == 0
    help_text = capsys.readouterr().out
    assert "单个序号或逗号分隔列表" in help_text
    assert "可重复指定" in help_text
    assert "--select 1 --select 3" in help_text


@pytest.mark.parametrize(
    ("selection_args", "expected_indexes"),
    [
        (["--select", "2"], [1]),
        (["--select", "3,1", "--select", "2"], [2, 0, 1]),
    ],
)
def test_highlight_reel_cli_passes_selected_indexes_to_export(
    selection_args: list[str],
    expected_indexes: list[int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def capture_export(
        _video: Path,
        _cues: list[object],
        selected: list[int],
        _output: Path,
        _subtitle_output: Path,
        **_kwargs: object,
    ) -> object:
        captured["selected"] = selected
        return type("Plan", (), {"duration": 1.0})()

    subtitles = tmp_path / "captions.srt"
    subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\n示例\n", encoding="utf-8")
    monkeypatch.setattr(cli, "export_montage", capture_export)

    result = main(
        [
            "highlight-reel",
            str(tmp_path / "input.mp4"),
            "--subtitles",
            str(subtitles),
            *selection_args,
            "--output",
            str(tmp_path / "output.mp4"),
            "--srt-output",
            str(tmp_path / "output.srt"),
        ]
    )

    assert result == 0
    assert captured["selected"] == expected_indexes


def test_highlight_reel_cli_rejects_hard_link_to_source(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "input.mp4"
    source.write_bytes(b"video")
    alias = tmp_path / "alias.mp4"
    alias.hardlink_to(source)
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\n示例\n", encoding="utf-8")

    result = main(
        [
            "highlight-reel",
            str(source),
            "--subtitles",
            str(subtitles),
            "--select",
            "1",
            "--output",
            str(alias),
            "--srt-output",
            str(tmp_path / "output.srt"),
        ]
    )

    assert result == 1
    assert "覆盖输入视频" in capsys.readouterr().err


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要本机 FFmpeg")
def test_highlight_reel_cli_exports_selected_video_and_remapped_srt(tmp_path: Path) -> None:
    source = Path(__file__).parent / "fixtures" / "sample.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "精彩合集.mp4"
    srt_output = tmp_path / "精彩合集.srt"
    subtitles.write_text(
        "1\n00:00:00,100 --> 00:00:00,500\n第一段\n\n"
        "2\n00:00:01,000 --> 00:00:01,400\n第二段\n\n"
        "3\n00:00:02,000 --> 00:00:02,400\n第三段\n",
        encoding="utf-8",
    )

    result = main(
        [
            "highlight-reel",
            str(source),
            "--subtitles",
            str(subtitles),
            "--select",
            "3,1",
            "--padding",
            "0.1",
            "--output",
            str(output),
            "--srt-output",
            str(srt_output),
        ]
    )

    assert result == 0
    assert output.is_file()
    probe = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type",
                "-of",
                "json",
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    assert float(probe["format"]["duration"]) == pytest.approx(1.2, abs=0.08)
    assert any(stream["codec_type"] == "audio" for stream in probe["streams"])
    cues = read_srt(srt_output)
    assert [cue.text for cue in cues] == ["第一段", "第三段"]
    assert [cue.start for cue in cues] == pytest.approx([0.1, 0.7], abs=0.01)
