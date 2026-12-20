from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

import captioncut.quote_clips as quote_clips
from captioncut.cli import main
from captioncut.quote_clips import export_subtitle_range_clip
from captioncut.subtitles import SubtitleCue, read_srt, write_srt, write_vtt

FIXTURE = Path(__file__).parent / "fixtures" / "sample.mp4"


@pytest.fixture
def source_files(tmp_path: Path) -> tuple[Path, Path]:
    video = tmp_path / "原始视频.mp4"
    subtitle = tmp_path / "原始字幕.srt"
    video.write_bytes(b"original video")
    subtitle.write_text(
        "\ufeff42\n00:00:00,100 --> 00:00:02,000\n未选中的前句\n\n"
        "7\n00:00:01,750 --> 00:00:02,125\n选中的第一句\n\n"
        "99\n00:00:02,625 --> 00:00:03,875\n选中的第二句\n第二行\n\n"
        "3\n00:00:03,500 --> 00:00:04,200\n未选中的后句\n",
        encoding="utf-8",
    )
    return video, subtitle


@pytest.fixture
def renderer(monkeypatch: pytest.MonkeyPatch) -> Mock:
    def render(video: Path, cues: object, output: Path, **bounds: float) -> Path:
        output.write_bytes(b"rendered video")
        return output

    mocked = Mock(side_effect=render)
    monkeypatch.setattr(quote_clips, "render_video", mocked)
    return mocked


def _snapshot(root: Path) -> dict[str, bytes | None]:
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


def test_export_selects_positions_before_rebasing(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    video, subtitle = source_files
    originals = [path.read_bytes() for path in source_files]
    output_video = tmp_path / "新目录" / "选段.mp4"
    output_srt = tmp_path / "新目录" / "选段.srt"

    result = export_subtitle_range_clip(video, subtitle, 2, 3, output_video, output_srt)

    assert result == {
        "video": str(output_video), "subtitle": str(output_srt),
        "start": 1.75, "end": 3.875,
    }
    renderer.assert_called_once()
    assert renderer.call_args.args[:2] == (video, read_srt(subtitle)[1:3])
    assert renderer.call_args.kwargs == {"start": 1.75, "end": 3.875}
    assert output_video.read_bytes() == b"rendered video"
    assert output_srt.read_text(encoding="utf-8") == (
        "1\n00:00:00,000 --> 00:00:00,375\n选中的第一句\n\n"
        "2\n00:00:00,875 --> 00:00:02,125\n选中的第二句\n第二行\n"
    )
    assert [path.read_bytes() for path in source_files] == originals
    assert not list(tmp_path.rglob(".captioncut-*"))


@pytest.mark.parametrize("first,last", [(1, 1), (1, 4), (4, 4)])
@pytest.mark.parametrize("extension", [".srt", ".VTT"])
def test_export_accepts_inclusive_single_full_and_last_ranges(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    first: int, last: int, extension: str,
) -> None:
    video, subtitle = source_files
    cues = read_srt(subtitle)
    if extension == ".VTT":
        subtitle = write_vtt(cues, tmp_path / "字幕.VTT")
    result = export_subtitle_range_clip(
        video, subtitle, first, last, tmp_path / "clip.mp4", tmp_path / "clip.srt"
    )

    selected = cues[first - 1:last]
    assert renderer.call_args.args[1] == selected
    assert (result["start"], result["end"]) == (selected[0].start, selected[-1].end)
    rebased = read_srt(result["subtitle"])
    assert len(rebased) == last - first + 1
    assert rebased[0].start == 0
    assert rebased[-1].end == pytest.approx(selected[-1].end - selected[0].start)


@pytest.mark.parametrize(
    "first,last,error",
    [
        (True, 2, TypeError), (1, False, TypeError), (1.0, 2, TypeError),
        (1, "2", TypeError), (None, 2, TypeError), (0, 1, ValueError),
        (-1, 2, ValueError), (3, 2, ValueError), (1, 5, ValueError),
    ],
)
def test_invalid_ranges_do_not_render_or_create_outputs(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    first: object, last: object, error: type[Exception],
) -> None:
    before = _snapshot(tmp_path)
    with pytest.raises(error):
        export_subtitle_range_clip(
            *source_files, first, last, tmp_path / "new/clip.mp4", tmp_path / "new/clip.srt"
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("content", ["", "1\nnot a timestamp\n字幕\n"])
def test_invalid_subtitle_input_leaves_no_outputs(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock, content: str
) -> None:
    source_files[1].write_text(content, encoding="utf-8")
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError):
        export_subtitle_range_clip(
            *source_files, 1, 1, tmp_path / "new/clip.mp4", tmp_path / "new/clip.srt"
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("target_index", [0, 1])
@pytest.mark.parametrize("kind", ["file", "directory", "dangling_symlink"])
def test_existing_outputs_are_never_overwritten(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    target_index: int, kind: str,
) -> None:
    outputs = [tmp_path / "clip.mp4", tmp_path / "clip.srt"]
    target = outputs[target_index]
    if kind == "directory":
        target.mkdir()
    elif kind == "dangling_symlink":
        target.symlink_to(tmp_path / "missing")
    else:
        target.write_bytes(b"existing output")
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="已存在"):
        export_subtitle_range_clip(*source_files, 2, 3, *outputs)

    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "source_index,target_index,alias",
    [(0, 0, "direct"), (1, 1, "direct"), (0, 1, "direct"),
     (1, 0, "direct"), (0, 0, "symlink"), (1, 1, "hardlink")],
)
def test_outputs_cannot_alias_either_source(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    source_index: int, target_index: int, alias: str,
) -> None:
    outputs = [tmp_path / "clip.mp4", tmp_path / "clip.srt"]
    if alias == "direct":
        outputs[target_index] = source_files[source_index]
    elif alias == "symlink":
        outputs[target_index].symlink_to(source_files[source_index])
    else:
        outputs[target_index].hardlink_to(source_files[source_index])
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError, match="源"):
        export_subtitle_range_clip(*source_files, 2, 3, *outputs)

    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


def test_output_paths_must_be_distinct(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    output = tmp_path / "new/clip.mp4"
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="同一文件"):
        export_subtitle_range_clip(*source_files, 2, 3, output, output)
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("phase", ["render", "subtitle", "publish"])
def test_failed_export_cleans_new_files_but_preserves_directories(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    monkeypatch: pytest.MonkeyPatch, phase: str,
) -> None:
    output_video = tmp_path / "new/video/clip.mp4"
    output_srt = tmp_path / "new/subtitles/clip.srt"
    originals = [path.read_bytes() for path in source_files]

    def failed_render(video: Path, cues: object, output: Path, **bounds: float) -> None:
        output.write_bytes(b"partial video")
        raise OSError("injected failure")

    def failed_subtitle(cues: object, output: Path) -> None:
        output.write_text("partial subtitle", encoding="utf-8")
        raise OSError("injected failure")

    original_link = quote_clips.os.link

    def failed_publish(source: Path, target: Path) -> None:
        if target == output_srt:
            raise OSError("injected failure")
        original_link(source, target)

    if phase == "render":
        renderer.side_effect = failed_render
    elif phase == "subtitle":
        monkeypatch.setattr(quote_clips, "write_srt", failed_subtitle)
    else:
        monkeypatch.setattr(quote_clips.os, "link", failed_publish)

    with pytest.raises(OSError, match="injected failure"):
        export_subtitle_range_clip(*source_files, 2, 3, output_video, output_srt)

    assert not output_video.exists()
    assert not output_srt.exists()
    assert not list(tmp_path.rglob(".captioncut-*"))
    assert [path.read_bytes() for path in source_files] == originals


def test_output_created_during_render_is_not_overwritten(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    output_video = tmp_path / "clip.mp4"
    output_srt = tmp_path / "clip.srt"
    original_render = renderer.side_effect

    def render_with_existing_output(*args: object, **kwargs: float) -> Path:
        output_srt.write_bytes(b"concurrent output")
        return original_render(*args, **kwargs)

    renderer.side_effect = render_with_existing_output
    with pytest.raises(FileExistsError):
        export_subtitle_range_clip(*source_files, 2, 3, output_video, output_srt)

    assert output_srt.read_bytes() == b"concurrent output"
    assert not output_video.exists()
    assert not list(tmp_path.rglob(".captioncut-*"))


@pytest.mark.parametrize("custom_subtitle", [False, True])
def test_cli_exports_default_or_explicit_srt_path(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    capsys: pytest.CaptureFixture[str], custom_subtitle: bool,
) -> None:
    output = tmp_path / "选段.mp4"
    subtitle = tmp_path / "自定字幕.srt" if custom_subtitle else output.with_suffix(".srt")
    arguments = [
        "subtitle-range-clip", str(source_files[0]), "-s", str(source_files[1]),
        "--range", "2:3", "-o", str(output),
    ]
    if custom_subtitle:
        arguments += ["--srt-output", str(subtitle)]

    assert main(arguments) == 0
    assert output.is_file() and subtitle.is_file()
    assert "2:3" in capsys.readouterr().out
    assert [cue.text for cue in read_srt(subtitle)] == ["选中的第一句", "选中的第二句\n第二行"]


@pytest.mark.parametrize("cue_range", ["0:2", "3:2", "1", "1:2:3", "1.5:2"])
def test_cli_rejects_malformed_ranges(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock, cue_range: str
) -> None:
    before = _snapshot(tmp_path)
    with pytest.raises(SystemExit) as error:
        main([
            "subtitle-range-clip", str(source_files[0]), "-s", str(source_files[1]),
            "--range", cue_range, "-o", str(tmp_path / "clip.mp4"),
        ])
    assert error.value.code == 2
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="需要本机 FFmpeg"
)
def test_export_reencodes_non_keyframe_bounds_and_preserves_sources(tmp_path: Path) -> None:
    video = tmp_path / "原视频.mp4"
    shutil.copyfile(FIXTURE, video)
    subtitle = write_srt([
        SubtitleCue(0.5, 1.0, "unselected before"),
        SubtitleCue(0.875, 1.125, "selected first"),
        SubtitleCue(1.375, 2.125, "selected second"),
        SubtitleCue(2.0, 2.5, "unselected after"),
    ], tmp_path / "原字幕.srt")
    originals = [video.read_bytes(), subtitle.read_bytes()]
    output_video = tmp_path / "output/clip.mp4"
    output_srt = tmp_path / "output/clip.srt"

    result = export_subtitle_range_clip(video, subtitle, 2, 3, output_video, output_srt)

    assert (result["start"], result["end"]) == (0.875, 2.125)
    assert read_srt(output_srt) == [
        SubtitleCue(0.0, 0.25, "selected first"),
        SubtitleCue(0.5, 1.25, "selected second"),
    ]
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_name,codec_type,start_time", "-of", "json", str(output_video),
    ], check=True, capture_output=True, text=True)
    media = json.loads(probe.stdout)
    assert float(media["format"]["duration"]) == pytest.approx(1.25, abs=0.08)
    assert {stream["codec_type"]: stream["codec_name"] for stream in media["streams"]} == {
        "video": "h264", "audio": "aac",
    }
    assert all(abs(float(stream["start_time"])) < 0.05 for stream in media["streams"])
    subprocess.run([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(output_video), "-f", "null", "-",
    ], check=True, capture_output=True)
    assert [video.read_bytes(), subtitle.read_bytes()] == originals
