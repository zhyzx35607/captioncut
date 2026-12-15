from __future__ import annotations

from pathlib import Path

import pytest

from captioncut import cli


def test_offset_range_cli_uses_one_based_inclusive_indexes_and_checks_selected_cues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "adjusted.srt"
    preview_output = tmp_path / "preview.mp4"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n未选中前\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\n选中一\n\n"
        "3\n00:00:03,000 --> 00:00:04,000\n选中二\n\n"
        "4\n00:00:07,000 --> 00:00:08,000\n未选中后\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 5.0)
    exported: dict[str, object] = {}

    def capture_preview(*args: object, **kwargs: object) -> Path:
        exported["args"] = args
        exported.update(kwargs)
        return preview_output

    monkeypatch.setattr(cli, "preview_video", capture_preview)

    result = cli.main(
        [
            "offset-range",
            str(subtitles),
            "--start-cue",
            "2",
            "--end-cue",
            "3",
            "--offset",
            "0.25",
            "--video",
            str(video),
            "--preview-output",
            str(preview_output),
            "--output",
            str(output),
        ]
    )

    assert result == 0
    preview_args = exported["args"]
    assert isinstance(preview_args, tuple)
    assert [cue.start for cue in preview_args[1]] == [1.0, 2.25, 3.25, 7.0]
    assert output.read_text(encoding="utf-8") == (
        "1\n00:00:01,000 --> 00:00:02,000\n未选中前\n\n"
        "2\n00:00:02,250 --> 00:00:03,250\n选中一\n\n"
        "3\n00:00:03,250 --> 00:00:04,250\n选中二\n\n"
        "4\n00:00:07,000 --> 00:00:08,000\n未选中后\n"
    )


def test_offset_range_preview_failure_does_not_write_srt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    video = tmp_path / "input.mp4"
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "adjusted.srt"
    preview_output = tmp_path / "preview.mp4"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n对白\n", encoding="utf-8"
    )
    existing_output = "existing output\n"
    output.write_text(existing_output, encoding="utf-8")
    monkeypatch.setattr(cli, "ffprobe_duration", lambda _video: 5.0)

    def fail_preview(*_args: object, **_kwargs: object) -> Path:
        raise OSError("preview failed")

    monkeypatch.setattr(cli, "preview_video", fail_preview)

    result = cli.main(
        [
            "offset-range",
            str(subtitles),
            "--start-cue",
            "1",
            "--end-cue",
            "1",
            "--offset",
            "0.25",
            "--video",
            str(video),
            "--preview-output",
            str(preview_output),
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert "preview failed" in capsys.readouterr().err
    assert output.read_text(encoding="utf-8") == existing_output


def test_offset_range_srt_write_failure_preserves_existing_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subtitles = tmp_path / "captions.srt"
    output = tmp_path / "adjusted.srt"
    subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n对白\n", encoding="utf-8"
    )
    existing_output = "existing output\n"
    output.write_text(existing_output, encoding="utf-8")

    def fail_write(_cues: object, path: str | Path) -> Path:
        Path(path).write_text("partial output", encoding="utf-8")
        raise OSError("write failed")

    monkeypatch.setattr(cli, "write_srt", fail_write)

    result = cli.main(
        [
            "offset-range",
            str(subtitles),
            "--start-cue",
            "1",
            "--end-cue",
            "1",
            "--offset",
            "0.25",
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert "write failed" in capsys.readouterr().err
    assert output.read_text(encoding="utf-8") == existing_output
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []
