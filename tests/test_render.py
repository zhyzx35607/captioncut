from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut import cli
from captioncut.caption_style_presets import PresetStore
from captioncut.subtitle_styles import DEFAULT_STYLE
from captioncut.video import render as video_render
from captioncut.video.render import _ass_interval

ROOT = Path(__file__).resolve().parents[1]


def test_ass_interval_keeps_subcentisecond_cues_visible_after_rounding() -> None:
    assert _ass_interval(0.003, 0.004) == ("0:00:00.00", "0:00:00.01")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "captioncut", *args],
        check=True,
        text=True,
        capture_output=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )


def _frame(video: Path, second: float) -> bytes:
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(second),
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout


def test_render_exports_clipped_subtitles_and_burns_them(tmp_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "examples" / "generate_sample.py"),
            "--output",
            str(video),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    source_srt = tmp_path / "captions.srt"
    source_srt.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n字幕已经烧录\n\n"
        "2\n00:00:01,500 --> 00:00:02,500\n片段中段字幕\n\n"
        "3\n00:00:02,500 --> 00:00:04,000\n片段后段字幕\n\n"
        "4\n00:00:04,100 --> 00:00:05,000\n片段外字幕\n",
        encoding="utf-8",
    )
    output = tmp_path / "captioned.mp4"
    clipped_srt = tmp_path / "clipped.srt"
    _run(
        "render",
        str(video),
        "-s",
        str(source_srt),
        "-o",
        str(output),
        "--srt-output",
        str(clipped_srt),
        "--start",
        "1",
        "--end",
        "3",
        "--offset",
        "0.1",
    )

    assert output.is_file() and output.stat().st_size > 0
    assert clipped_srt.read_text(encoding="utf-8") == (
        "1\n00:00:00,000 --> 00:00:00,600\n字幕已经烧录\n\n"
        "2\n00:00:00,600 --> 00:00:01,600\n片段中段字幕\n\n"
        "3\n00:00:01,600 --> 00:00:02,000\n片段后段字幕\n"
    )

    duration = float(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    assert duration == pytest.approx(2, abs=0.12)

    unburned = tmp_path / "unburned.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            "1",
            "-i",
            str(video),
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "medium",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(unburned),
        ],
        check=True,
        capture_output=True,
    )
    rendered_frame = _frame(output, 0.3)
    plain_frame = _frame(unburned, 0.3)
    assert len(rendered_frame) == len(plain_frame)
    changed_bytes = sum(
        abs(rendered - plain) > 20 for rendered, plain in zip(rendered_frame, plain_frame)
    )
    assert changed_bytes > 1_000


@pytest.mark.parametrize(
    ("offset", "expected_srt"),
    [
        (
            "0.25",
            "1\n00:00:00,000 --> 00:00:00,750\n第一句\n\n"
            "2\n00:00:00,750 --> 00:00:01,000\n第二句\n",
        ),
        (
            "-0.25",
            "1\n00:00:00,000 --> 00:00:00,250\n第一句\n\n"
            "2\n00:00:00,250 --> 00:00:01,000\n第二句\n",
        ),
    ],
)
def test_render_cli_applies_signed_offset_before_clipping_preview_range(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offset: str,
    expected_srt: str,
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "preview.mp4"
    clipped_srt = tmp_path / "preview.srt"
    subtitles.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n第一句\n\n"
        "2\n00:00:01,500 --> 00:00:02,500\n第二句\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 3.0)
    rendered: dict[str, object] = {}

    def capture_render(*args: object, **kwargs: object) -> Path:
        rendered["args"] = args
        rendered.update(kwargs)
        return output

    monkeypatch.setattr(cli, "render_video", capture_render)

    result = cli.main(
        [
            "render",
            str(video),
            "-s",
            str(subtitles),
            "-o",
            str(output),
            "--srt-output",
            str(clipped_srt),
            "--start",
            "1",
            "--end",
            "2",
            "--offset",
            offset,
        ]
    )

    assert result == 0
    assert rendered["start"] == 1
    assert rendered["end"] == 2
    assert clipped_srt.read_text(encoding="utf-8") == expected_srt


@pytest.mark.parametrize(
    ("option", "milliseconds", "expected_start", "expected_srt"),
    [
        (
            "--advance-ms",
            "250",
            0.75,
            "1\n00:00:00,750 --> 00:00:01,750\n对白\n",
        ),
        (
            "--delay-ms",
            "250",
            1.25,
            "1\n00:00:01,250 --> 00:00:02,250\n对白\n",
        ),
    ],
)
def test_render_cli_millisecond_offset_matches_burned_and_exported_subtitles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    option: str,
    milliseconds: str,
    expected_start: float,
    expected_srt: str,
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "output.mp4"
    clipped_srt = tmp_path / "output.srt"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n对白\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 4.0)
    rendered: dict[str, object] = {}

    def capture_render(*args: object, **kwargs: object) -> Path:
        rendered["args"] = args
        rendered.update(kwargs)
        return output

    monkeypatch.setattr(cli, "render_video", capture_render)

    result = cli.main(
        [
            "render",
            str(video),
            "-s",
            str(subtitles),
            "-o",
            str(output),
            "--srt-output",
            str(clipped_srt),
            option,
            milliseconds,
        ]
    )

    assert result == 0
    render_args = rendered["args"]
    assert isinstance(render_args, tuple)
    assert [(cue.start, cue.end, cue.text) for cue in render_args[1]] == [
        (expected_start, expected_start + 1, "对白")
    ]
    assert clipped_srt.read_text(encoding="utf-8") == expected_srt


@pytest.mark.parametrize(
    ("suffix", "source_text", "expected_text"),
    [
        (
            ".srt",
            "1\n00:00:00,000 --> 00:00:00,250\n边界处结束\n\n"
            "2\n00:00:00,125 --> 00:00:00,750\n第一行\n第二行\n\n"
            "3\n00:00:00,750 --> 00:00:01,125\n<b>标记保留</b>\n",
            "1\n00:00:00,000 --> 00:00:00,500\n第一行\n第二行\n\n"
            "2\n00:00:00,500 --> 00:00:00,875\n<b>标记保留</b>\n",
        ),
        (
            ".vtt",
            "WEBVTT\n\n"
            "00:00:00.000 --> 00:00:00.250\n边界处结束\n\n"
            "00:00:00.125 --> 00:00:00.750\n第一行\n第二行\n\n"
            "00:00:00.750 --> 00:00:01.125\n<b>标记保留</b>\n",
            "WEBVTT\n\n"
            "00:00:00.000 --> 00:00:00.500\n第一行\n第二行\n\n"
            "00:00:00.500 --> 00:00:00.875\n<b>标记保留</b>\n",
        ),
    ],
)
def test_render_cli_advance_drops_zero_boundary_and_preserves_srt_or_vtt_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    suffix: str,
    source_text: str,
    expected_text: str,
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / f"captions{suffix}"
    output = tmp_path / "output.mp4"
    exported = tmp_path / f"shifted{suffix}"
    subtitles.write_text(source_text, encoding="utf-8")
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 2.0)
    rendered_cues: list[tuple[float, float, str]] = []

    def capture_render(*args: object, **kwargs: object) -> Path:
        rendered_cues.extend(
            (cue.start, cue.end, cue.text) for cue in args[1]
        )
        return output

    monkeypatch.setattr(cli, "render_video", capture_render)

    result = cli.main(
        [
            "render",
            str(video),
            "-s",
            str(subtitles),
            "-o",
            str(output),
            "--srt-output",
            str(exported),
            "--advance-ms",
            "250",
        ]
    )

    assert result == 0
    assert rendered_cues == [
        (-0.125, 0.5, "第一行\n第二行"),
        (0.5, 0.875, "<b>标记保留</b>"),
    ]
    assert exported.read_text(encoding="utf-8") == expected_text
    assert subtitles.read_text(encoding="utf-8") == source_text


def test_subtitle_offset_options_are_mutually_exclusive_and_described_in_chinese(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = cli.build_parser()
    with pytest.raises(SystemExit) as help_result:
        parser.parse_args(["preview", "--help"])

    assert help_result.value.code == 0
    help_text = capsys.readouterr().out
    assert "--offset 秒" in help_text
    assert "--advance-ms 毫秒" in help_text
    assert "--delay-ms 毫秒" in help_text
    assert "正数表示提前" in help_text
    assert "正数表示延后" in help_text

    with pytest.raises(SystemExit) as conflict_result:
        parser.parse_args(
            [
                "render",
                "input.mp4",
                "-s",
                "captions.srt",
                "-o",
                "output.mp4",
                "--advance-ms",
                "100",
                "--offset",
                "0.1",
            ]
        )
    assert conflict_result.value.code == 2


def test_preview_cli_reports_first_shifted_subtitle_and_missing_video_start_caption(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text(
        "1\n00:00:00,500 --> 00:00:01,000\n对白\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 4.0)
    monkeypatch.setattr(
        cli,
        "preview_video",
        lambda _video, _cues, output, **_kwargs: output,
    )

    result = cli.main(
        [
            "preview",
            str(tmp_path / "input.mp4"),
            "-s",
            str(subtitles),
            "-o",
            str(tmp_path / "preview.mp4"),
            "--delay-ms",
            "500",
        ]
    )

    output = capsys.readouterr().out
    assert result == 0
    assert "偏移后首条有效字幕时间：1.000–1.500 秒" in output
    assert "字幕从视频开始后 1.000 秒才出现，视频起点处没有字幕" in output


@pytest.mark.parametrize(
    ("option", "milliseconds", "expected_start"),
    [("--advance-ms", "250", 0.75), ("--delay-ms", "250", 1.25)],
)
def test_crop_cli_passes_millisecond_shifted_cues_to_exporter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    option: str,
    milliseconds: str,
    expected_start: float,
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "output.mp4"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n对白\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 4.0)
    exported: dict[str, object] = {}

    def capture_crop(*args: object, **kwargs: object) -> Path:
        exported["args"] = args
        exported.update(kwargs)
        return output

    monkeypatch.setattr(cli, "export_crop", capture_crop)

    result = cli.main(
        [
            "crop",
            str(video),
            "--ratio",
            "4:5",
            "-s",
            str(subtitles),
            "-o",
            str(output),
            option,
            milliseconds,
        ]
    )

    assert result == 0
    assert exported["subtitles"] == [
        cli.SubtitleCue(expected_start, expected_start + 1, "对白")
    ]


@pytest.mark.parametrize(
    ("offset", "expected_start"),
    [("0.25", 1.25), ("-0.25", 0.75)],
)
def test_preview_cli_passes_offset_range_and_style_to_exporter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offset: str,
    expected_start: float,
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "preview.mp4"
    original_srt = "1\n00:00:01,000 --> 00:00:02,000\n对白\n"
    subtitles.write_text(original_srt, encoding="utf-8")
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 4.0)
    exported: dict[str, object] = {}

    def capture_preview(*args: object, **kwargs: object) -> Path:
        exported["args"] = args
        exported.update(kwargs)
        return output

    monkeypatch.setattr(cli, "preview_video", capture_preview)

    result = cli.main(
        [
            "preview",
            str(video),
            "-s",
            str(subtitles),
            "-o",
            str(output),
            "--start",
            "1.5",
            "--duration",
            "2.25",
            "--offset",
            offset,
            "--font-size",
            "44",
            "--color",
            "#DDEEFF",
            "--position-x",
            "21",
            "--position-y",
            "87",
        ]
    )

    assert result == 0
    args = exported["args"]
    assert isinstance(args, tuple)
    assert args[0] == video
    assert [(cue.start, cue.end, cue.text) for cue in args[1]] == [
        (expected_start, expected_start + 1.0, "对白")
    ]
    assert args[2] == output
    assert exported["start"] == 1.5
    assert exported["duration"] == 2.25
    assert exported["style"] == DEFAULT_STYLE | {
        "font_size": 44,
        "color": "#DDEEFF",
        "position_x": 21,
        "position_y": 87,
    }
    assert subtitles.read_text(encoding="utf-8") == original_srt


def test_preview_cli_refuses_to_overwrite_input_subtitles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    original_srt = "1\n00:00:01,000 --> 00:00:02,000\n对白\n"
    subtitles.write_text(original_srt, encoding="utf-8")

    result = cli.main(
        ["preview", str(video), "-s", str(subtitles), "-o", str(subtitles)]
    )

    assert result == 1
    assert "预览输出路径不能覆盖输入视频或输入字幕文件" in capsys.readouterr().err
    assert subtitles.read_text(encoding="utf-8") == original_srt


def test_render_cli_refuses_to_overwrite_input_subtitles_with_srt_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subtitles = tmp_path / "captions.srt"
    original_srt = "1\n00:00:01,000 --> 00:00:02,000\n对白\n"
    subtitles.write_text(original_srt, encoding="utf-8")

    def unexpected_render(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("rendering should not start when the SRT output aliases its source")

    monkeypatch.setattr(cli, "render_video", unexpected_render)

    result = cli.main(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "-s",
            str(subtitles),
            "-o",
            str(tmp_path / "output.mp4"),
            "--srt-output",
            str(subtitles),
        ]
    )

    assert result == 1
    assert "字幕输出路径不能覆盖输入视频、输入字幕或视频成片" in capsys.readouterr().err
    assert subtitles.read_text(encoding="utf-8") == original_srt


def test_render_cli_reports_missing_ffmpeg_clearly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text("1\n00:00:01,000 --> 00:00:02,000\n对白\n", encoding="utf-8")
    monkeypatch.setattr(
        video_render,
        "_video_info",
        lambda _video: (3.0, video_render._VideoSize(640, 360)),
    )
    monkeypatch.setattr(video_render.shutil, "which", lambda _name: None)

    result = cli.main(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "-s",
            str(subtitles),
            "-o",
            str(tmp_path / "output.mp4"),
        ]
    )

    assert result == 1
    assert capsys.readouterr().err.strip() == (
        "错误：找不到 ffmpeg，请先安装 FFmpeg 并确保它在 PATH 中。"
    )


def test_render_cli_rejects_offset_cues_past_video_duration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "output.mp4"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:01,500\n字幕\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 2.0)

    def unexpected_render(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("rendering should not start for an overflowing cue")

    monkeypatch.setattr(cli, "render_video", unexpected_render)

    result = cli.main(
        [
            "render",
            str(video),
            "-s",
            str(subtitles),
            "-o",
            str(output),
            "--offset",
            "0.75",
        ]
    )

    assert result == 1
    assert "字幕偏移后超出源视频时长" in capsys.readouterr().err


def test_render_cli_rejects_offset_that_removes_all_subtitles(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text(
        "1\n00:00:00,200 --> 00:00:00,500\n字幕\n",
        encoding="utf-8",
    )

    result = cli.main(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "-s",
            str(subtitles),
            "-o",
            str(tmp_path / "output.mp4"),
            "--offset",
            "-1",
        ]
    )

    assert result == 1
    assert "字幕偏移后没有可用字幕" in capsys.readouterr().err


@pytest.mark.parametrize("selector", ["字号加粗", "preset-id"])
def test_render_uses_saved_style_preset_from_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, selector: str
) -> None:
    workspace = tmp_path / "workspace"
    expected_style = DEFAULT_STYLE | {"font_size": 52, "color": "#FFE600"}
    preset = PresetStore(workspace / "subtitle-style-presets.json").save(
        "字号加粗", expected_style
    )
    args = cli.build_parser().parse_args(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "-s",
            str(tmp_path / "captions.srt"),
            "-o",
            str(tmp_path / "output.mp4"),
            "--workspace",
            str(workspace),
            "--style-preset",
            preset["id"] if selector == "preset-id" else selector,
        ]
    )
    Path(args.subtitles).write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n字幕\n", encoding="utf-8"
    )
    rendered: dict = {}
    monkeypatch.setattr(
        cli,
        "render_video",
        lambda *positional, **keyword: rendered.update(keyword),
    )

    assert cli._render(args) == 0

    assert rendered["style"] == preset["style"]


@pytest.mark.parametrize("selector", ["yellow", "醒目黄字"])
def test_render_uses_builtin_style_preset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, selector: str
) -> None:
    args = cli.build_parser().parse_args(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "-s",
            str(tmp_path / "captions.srt"),
            "-o",
            str(tmp_path / "output.mp4"),
            "--style-preset",
            selector,
        ]
    )
    Path(args.subtitles).write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n字幕\n", encoding="utf-8"
    )
    rendered: dict = {}
    monkeypatch.setattr(
        cli,
        "render_video",
        lambda *positional, **keyword: rendered.update(keyword),
    )

    assert cli._render(args) == 0

    assert rendered["style"]["color"] == "#FFE34D"
    assert rendered["style"]["font_size"] == 42


def test_render_does_not_apply_saved_default_without_style_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    store = PresetStore(workspace / "subtitle-style-presets.json")
    preset = store.save("默认样式", DEFAULT_STYLE | {"font_size": 52})
    store.set_default(preset["id"])
    args = cli.build_parser().parse_args(
        [
            "render",
            str(tmp_path / "input.mp4"),
            "-s",
            str(tmp_path / "captions.srt"),
            "-o",
            str(tmp_path / "output.mp4"),
            "--workspace",
            str(workspace),
        ]
    )
    Path(args.subtitles).write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n字幕\n", encoding="utf-8"
    )
    rendered: dict = {}
    monkeypatch.setattr(
        cli,
        "render_video",
        lambda *positional, **keyword: rendered.update(keyword),
    )

    assert cli._render(args) == 0

    assert rendered["style"] is None


def test_render_rejects_style_file_with_style_preset(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as error:
        cli.build_parser().parse_args(
            [
                "render",
                "input.mp4",
                "-s",
                "captions.srt",
                "-o",
                "output.mp4",
                "--style-file",
                "style.json",
                "--style-preset",
                "my-style",
            ]
        )

    assert error.value.code == 2


def test_render_cli_burns_builtin_style_preset(tmp_path: Path) -> None:
    output = tmp_path / "captioned-yellow.mp4"
    _run(
        "render",
        str(ROOT / "tests" / "fixtures" / "sample.mp4"),
        "--subtitles",
        str(ROOT / "examples" / "short.srt"),
        "--output",
        str(output),
        "--style-preset",
        "yellow",
    )

    assert output.is_file() and output.stat().st_size > 0
    frame = _frame(output, 1)
    yellow_pixels = sum(
        red > 190 and green > 145 and blue < 135
        for red, green, blue in zip(frame[0::3], frame[1::3], frame[2::3])
    )
    assert yellow_pixels > 30


def test_render_burns_subcentisecond_cue_into_first_frame(tmp_path: Path) -> None:
    video = tmp_path / "single-frame.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=640x360:r=25:d=0.04",
            "-frames:v",
            "1",
            "-c:v",
            "libx264",
            "-crf",
            "0",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    source_srt = tmp_path / "subcentisecond.srt"
    source_srt.write_text(
        "1\n00:00:00,003 --> 00:00:00,004\n边界字幕\n",
        encoding="utf-8",
    )
    output = tmp_path / "captioned.mp4"
    _run("render", str(video), "-s", str(source_srt), "-o", str(output))

    source_frame = _frame(video, 0)
    rendered_frame = _frame(output, 0)
    assert len(rendered_frame) == len(source_frame)
    row_bytes = 640 * 3
    subtitle_region_start = 300 * row_bytes
    changed_bytes = sum(
        abs(rendered - source) > 20
        for rendered, source in zip(
            rendered_frame[subtitle_region_start:], source_frame[subtitle_region_start:]
        )
    )
    assert changed_bytes > 1_000


def test_render_refuses_to_overwrite_input_video(tmp_path: Path) -> None:
    video = ROOT / "tests" / "fixtures" / "sample.mp4"
    original_video = video.read_bytes()
    source_srt = tmp_path / "captions.srt"
    source_srt.write_text(
        "1\n00:00:00,250 --> 00:00:01,000\n保留原视频\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "render",
            str(video),
            "--subtitles",
            str(source_srt),
            "--output",
            str(video),
        ],
        check=False,
        text=True,
        capture_output=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )

    assert result.returncode == 1
    assert "不能覆盖输入视频" in result.stderr
    assert video.read_bytes() == original_video
