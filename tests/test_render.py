from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from captioncut import cli
from captioncut.caption_style_presets import PresetStore
from captioncut.subtitle_styles import DEFAULT_STYLE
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
