from __future__ import annotations

from pathlib import Path

import pytest

from captioncut import cli
from captioncut.subtitle_styles import DEFAULT_STYLE
from captioncut.video import VideoError, preview_video
from captioncut.video import render as render_module


def _write_subtitles(path: Path) -> None:
    path.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\nPreview caption\n",
        encoding="utf-8",
    )


def test_preview_video_maps_start_and_duration_to_render_range(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = tmp_path / "input.mp4"
    output = tmp_path / "preview.mp4"
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    expected_style = DEFAULT_STYLE | {"font_size": 54, "position_x": 32}

    def capture_render(*args: object, **kwargs: object) -> Path:
        calls.append((args, kwargs))
        return output

    monkeypatch.setattr(render_module, "render_video", capture_render)

    result = preview_video(
        video,
        [],
        output,
        start=1.25,
        duration=2.5,
        style=expected_style,
    )

    assert result == output
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == (video, [], output)
    assert kwargs["start"] == 1.25
    assert kwargs["end"] == 3.75
    assert kwargs["style"] == expected_style


@pytest.mark.parametrize(
    ("start", "duration"),
    [(float("nan"), 1), (0, 0), (0, float("inf")), (-1, 1)],
)
def test_preview_video_rejects_invalid_time_range(
    start: float, duration: float
) -> None:
    with pytest.raises(VideoError):
        preview_video("input.mp4", [], "preview.mp4", start=start, duration=duration)


def test_render_reports_ffmpeg_exit_code_when_no_error_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = tmp_path / "input.mp4"
    video.write_bytes(b"source")
    monkeypatch.setattr(
        render_module,
        "_video_info",
        lambda _video: (4.0, render_module._VideoSize(320, 240)),
    )
    monkeypatch.setattr(render_module, "_binary", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(
        render_module.subprocess,
        "run",
        lambda *_args, **_kwargs: render_module.subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr=""
        ),
    )

    with pytest.raises(VideoError, match="退出码 1.*未提供错误详情"):
        render_module.render_video(
            video,
            [],
            tmp_path / "output.mp4",
            start=0,
            end=1,
            burn_subtitles=False,
        )


def test_preview_cli_passes_range_and_style_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "preview.mp4"
    _write_subtitles(subtitles)
    captured: dict[str, object] = {}
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 5.0)

    def capture_preview(
        video_arg: Path,
        cues: list[object],
        output_arg: Path,
        *,
        start: float,
        duration: float,
        style: dict[str, object],
    ) -> Path:
        captured.update(
            video=video_arg,
            cues=cues,
            output=output_arg,
            start=start,
            duration=duration,
            style=style,
        )
        return output_arg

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
            "1.25",
            "--duration",
            "2.5",
            "--offset",
            "0.25",
            "--font-size",
            "54",
            "--color",
            "#F0A020",
            "--position-x",
            "32",
            "--position-y",
            "74",
        ]
    )

    assert result == 0
    assert captured["video"] == video
    assert captured["output"] == output
    assert captured["start"] == 1.25
    assert captured["duration"] == 2.5
    assert captured["style"] == DEFAULT_STYLE | {
        "font_size": 54,
        "color": "#F0A020",
        "position_x": 32,
        "position_y": 74,
    }
    cues = captured["cues"]
    assert isinstance(cues, list) and len(cues) == 1
    assert cues[0].text == "Preview caption"
    assert cues[0].start == 0.75
    assert cues[0].end == 2.25


def test_preview_cli_defaults_to_three_seconds_and_default_style(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    subtitles = tmp_path / "captions.srt"
    _write_subtitles(subtitles)
    captured: dict[str, object] = {}

    def capture_preview(*args: object, **kwargs: object) -> Path:
        captured.update(kwargs)
        return Path(args[2])

    monkeypatch.setattr(cli, "preview_video", capture_preview)

    result = cli.main(
        [
            "preview",
            str(tmp_path / "input.mp4"),
            "-s",
            str(subtitles),
            "-o",
            str(tmp_path / "preview.mp4"),
        ]
    )

    assert result == 0
    assert captured["start"] == 0
    assert captured["duration"] == 3
    assert captured["style"] == DEFAULT_STYLE


def test_preview_cli_rejects_offset_cues_past_video_duration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:01,500\nPreview caption\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 2.0)

    def unexpected_preview(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("preview rendering should not start for an overflowing cue")

    monkeypatch.setattr(cli, "preview_video", unexpected_preview)

    result = cli.main(
        [
            "preview",
            str(tmp_path / "input.mp4"),
            "-s",
            str(subtitles),
            "-o",
            str(tmp_path / "preview.mp4"),
            "--offset",
            "0.75",
        ]
    )

    assert result == 1
    assert "字幕偏移后超出源视频时长" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("content", "expected_error"),
    [
        ("", "字幕文件没有可用的字幕内容"),
        (
            "1\nnot-a-time --> 00:00:01,000\nCaption\n",
            "无效的字幕时间码",
        ),
    ],
)
def test_preview_cli_reports_chinese_errors_for_empty_or_malformed_srt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    content: str,
    expected_error: str,
) -> None:
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text(content, encoding="utf-8")

    def unexpected_preview(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("preview rendering should not start for invalid subtitles")

    monkeypatch.setattr(cli, "preview_video", unexpected_preview)

    result = cli.main(
        [
            "preview",
            str(tmp_path / "input.mp4"),
            "-s",
            str(subtitles),
            "-o",
            str(tmp_path / "preview.mp4"),
        ]
    )

    assert result == 1
    assert expected_error in capsys.readouterr().err


@pytest.mark.parametrize("protected_output", ["video", "subtitles"])
def test_preview_cli_refuses_to_overwrite_an_input_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    protected_output: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    video.write_bytes(b"source video")
    _write_subtitles(subtitles)
    originals = {video: video.read_bytes(), subtitles: subtitles.read_bytes()}
    output = video if protected_output == "video" else subtitles

    def unexpected_preview(*args: object, **kwargs: object) -> Path:
        raise AssertionError("preview rendering should not start for a protected path")

    monkeypatch.setattr(cli, "preview_video", unexpected_preview)

    result = cli.main(
        [
            "preview",
            str(video),
            "-s",
            str(subtitles),
            "-o",
            str(output),
        ]
    )

    assert result == 1
    assert "不能覆盖" in capsys.readouterr().err
    assert {path: path.read_bytes() for path in originals} == originals
