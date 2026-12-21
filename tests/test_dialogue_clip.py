from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

import captioncut.cli as cli
import captioncut.quote_clips as quote_clips
from captioncut.quote_clips import export_dialogue_clip
from captioncut.subtitles import SubtitleCue, read_srt, write_srt, write_vtt


@pytest.fixture
def source_files(tmp_path: Path) -> tuple[Path, Path]:
    video = tmp_path / "source.mp4"
    subtitle = tmp_path / "source.srt"
    video.write_bytes(b"source video")
    subtitle.write_text(
        "1\n00:00:00,200 --> 00:00:01,000\n之前一句\n\n"
        "2\n00:00:01,500 --> 00:00:02,000\n目标对话\n\n"
        "3\n00:00:02,000 --> 00:00:02,600\n目标后一句\n",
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
    monkeypatch.setattr(quote_clips, "ffprobe_duration", lambda video: 2.25)
    return mocked


def _snapshot(root: Path) -> dict[str, bytes | None]:
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


def test_export_dialogue_clip_searches_expands_clamps_and_rebases(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    video, subtitle = source_files
    originals = [path.read_bytes() for path in source_files]
    output_video = tmp_path / "out" / "clip.mp4"
    output_srt = tmp_path / "out" / "clip.srt"

    result = export_dialogue_clip(
        video,
        subtitle,
        "目标",
        output_video,
        output_srt,
        match_number=1,
        before=1.0,
        after=1.0,
    )

    assert result["video"] == str(output_video)
    assert result["subtitle"] == str(output_srt)
    assert result["start"] == 0.5
    assert result["end"] == 2.25
    assert result["match_number"] == 1
    assert result["match_count"] == 2
    assert result["match"] == {
        "index": 1,
        "start": 1.5,
        "end": 2.0,
        "text": "目标对话",
    }
    renderer.assert_called_once()
    assert renderer.call_args.kwargs == {"start": 0.5, "end": 2.25}
    assert output_video.read_bytes() == b"rendered video"
    assert read_srt(output_srt) == [
        SubtitleCue(0.0, 0.5, "之前一句"),
        SubtitleCue(1.0, 1.5, "目标对话"),
        SubtitleCue(1.5, 1.75, "目标后一句"),
    ]
    assert [path.read_bytes() for path in source_files] == originals
    assert not list(tmp_path.rglob(".captioncut-*"))


@pytest.mark.parametrize(
    "number,index,start,end",
    [(1, 1, 1.5, 1.8), (2, 2, 1.5, 1.9), (3, 0, 2.0, 2.25)],
)
def test_export_dialogue_clip_accepts_vtt_and_selects_sorted_match(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    number: int, index: int, start: float, end: float,
) -> None:
    video, _ = source_files
    vtt = write_vtt(
        [
            SubtitleCue(2.0, 2.6, "Later TARGET"),
            SubtitleCue(1.5, 1.8, "Earlier Target"),
            SubtitleCue(1.5, 1.9, "Same time target"),
        ],
        tmp_path / "source.VTT",
    )

    result = export_dialogue_clip(
        video,
        vtt,
        "  tArGeT  ",
        tmp_path / "clip.mp4",
        tmp_path / "clip.srt",
        match_number=number,
    )

    assert result["match"]["index"] == index
    assert result["start"] == start
    assert result["end"] == end


def test_export_dialogue_clip_clamps_before_zero(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    output_srt = tmp_path / "clip.srt"

    result = export_dialogue_clip(
        *source_files, "之前", tmp_path / "clip.mp4", output_srt,
        match_number=1, before=10.0,
    )

    assert (result["start"], result["end"]) == (0.0, 1.0)
    assert read_srt(output_srt) == [SubtitleCue(0.2, 1.0, "之前一句")]


def test_export_dialogue_clip_excludes_cues_touching_interval_boundaries(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    video, subtitle = source_files
    write_srt(
        [
            SubtitleCue(0.0, 0.5, "恰好结束"),
            SubtitleCue(0.4, 0.6, "跨过起点"),
            SubtitleCue(0.75, 1.0, "目标"),
            SubtitleCue(1.2, 1.4, "跨过终点"),
            SubtitleCue(1.25, 1.5, "恰好开始"),
        ],
        subtitle,
    )
    output_srt = tmp_path / "clip.srt"

    export_dialogue_clip(
        video, subtitle, "目标", tmp_path / "clip.mp4", output_srt,
        match_number=1, before=0.25, after=0.25,
    )

    assert read_srt(output_srt) == [
        SubtitleCue(0.0, 0.1, "跨过起点"),
        SubtitleCue(0.25, 0.5, "目标"),
        SubtitleCue(0.7, 0.75, "跨过终点"),
    ]


@pytest.mark.parametrize(
    "kwargs,error",
    [
        ({"match_number": 0}, ValueError),
        ({"match_number": 3}, ValueError),
        ({"match_number": True}, TypeError),
        ({"match_number": 1.0}, TypeError),
        ({"match_number": "1"}, TypeError),
        ({"match_number": 1, "before": -1}, ValueError),
        ({"match_number": 1, "after": float("inf")}, ValueError),
        ({"match_number": 1, "before": float("nan")}, ValueError),
        ({"match_number": 1, "before": True}, TypeError),
        ({"match_number": 1, "after": "invalid"}, ValueError),
    ],
)
def test_export_dialogue_clip_rejects_invalid_selection_or_roll(
    tmp_path: Path,
    source_files: tuple[Path, Path],
    renderer: Mock,
    kwargs: dict[str, object],
    error: type[Exception],
) -> None:
    before = _snapshot(tmp_path)
    with pytest.raises(error):
        export_dialogue_clip(
            *source_files,
            "目标",
            tmp_path / "clip.mp4",
            tmp_path / "clip.srt",
            **kwargs,
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("query,error", [("", ValueError), (" \t", ValueError), (None, TypeError)])
def test_export_dialogue_clip_rejects_empty_or_invalid_queries(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    query: object, error: type[Exception],
) -> None:
    before = _snapshot(tmp_path)
    with pytest.raises(error):
        export_dialogue_clip(
            *source_files, query, tmp_path / "out/clip.mp4", tmp_path / "out/clip.srt",
            match_number=1,
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


def test_export_dialogue_clip_rejects_missing_matches_without_outputs(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="未找到"):
        export_dialogue_clip(
            *source_files, "没有的台词", tmp_path / "out/clip.mp4", tmp_path / "out/clip.srt",
            match_number=1,
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "name,content",
    [("invalid.txt", "字幕内容"), ("empty.srt", ""), ("invalid.srt", "无效字幕")],
)
def test_export_dialogue_clip_rejects_unusable_subtitle_files(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    name: str, content: str,
) -> None:
    subtitle = tmp_path / name
    subtitle.write_text(content, encoding="utf-8")
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError):
        export_dialogue_clip(
            source_files[0], subtitle, "目标", tmp_path / "out/clip.mp4", tmp_path / "out/clip.srt",
            match_number=1,
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("duration", [0.0, -1.0, float("nan"), float("inf")])
def test_export_dialogue_clip_rejects_invalid_video_duration(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    monkeypatch: pytest.MonkeyPatch, duration: float,
) -> None:
    monkeypatch.setattr(quote_clips, "ffprobe_duration", lambda video: duration)
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="视频时长"):
        export_dialogue_clip(
            *source_files, "目标", tmp_path / "out/clip.mp4", tmp_path / "out/clip.srt",
            match_number=1,
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("start,end", [(2.25, 3.0), (3.0, 4.0)])
def test_export_dialogue_clip_rejects_match_outside_video_even_with_context(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    start: float, end: float,
) -> None:
    write_srt(
        [SubtitleCue(0.5, 1.0, "可用前句"), SubtitleCue(start, end, "目标")],
        source_files[1],
    )
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="匹配字幕不在视频"):
        export_dialogue_clip(
            *source_files, "目标", tmp_path / "out/clip.mp4", tmp_path / "out/clip.srt",
            match_number=1, before=100.0, after=100.0,
        )
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("target_index", [0, 1])
@pytest.mark.parametrize("kind", ["file", "directory", "dangling_symlink"])
def test_export_dialogue_clip_preserves_existing_outputs(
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
        export_dialogue_clip(*source_files, "目标", *outputs, match_number=1)

    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "source_index,target_index,alias",
    [(0, 0, "direct"), (0, 1, "direct"), (1, 0, "direct"),
     (1, 1, "direct"), (0, 1, "symlink"), (1, 0, "hardlink")],
)
def test_export_dialogue_clip_protects_source_files_and_aliases(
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
        export_dialogue_clip(*source_files, "目标", *outputs, match_number=1)

    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


def test_export_dialogue_clip_requires_distinct_output_paths(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock
) -> None:
    output = tmp_path / "out/clip.mp4"
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="同一文件"):
        export_dialogue_clip(*source_files, "目标", output, output, match_number=1)
    renderer.assert_not_called()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("phase", ["render", "subtitle", "publish"])
def test_export_dialogue_clip_cleans_partial_outputs_after_failure(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    monkeypatch: pytest.MonkeyPatch, phase: str,
) -> None:
    output_video = tmp_path / "out/video/clip.mp4"
    output_srt = tmp_path / "out/subtitle/clip.srt"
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
        export_dialogue_clip(
            *source_files, "目标", output_video, output_srt, match_number=1,
        )

    assert not output_video.exists()
    assert not output_srt.exists()
    assert not list(tmp_path.rglob(".captioncut-*"))
    assert [path.read_bytes() for path in source_files] == originals


@pytest.mark.parametrize("target_index", [0, 1])
def test_export_dialogue_clip_preserves_outputs_created_during_render(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock, target_index: int,
) -> None:
    outputs = [tmp_path / "clip.mp4", tmp_path / "clip.srt"]
    concurrent_output = outputs[target_index]
    original_render = renderer.side_effect

    def render_with_existing_output(*args: object, **kwargs: float) -> Path:
        concurrent_output.write_bytes(b"concurrent output")
        return original_render(*args, **kwargs)

    renderer.side_effect = render_with_existing_output
    with pytest.raises(FileExistsError):
        export_dialogue_clip(*source_files, "目标", *outputs, match_number=1)

    assert concurrent_output.read_bytes() == b"concurrent output"
    assert not outputs[1 - target_index].exists()
    assert not list(tmp_path.rglob(".captioncut-*"))


def test_export_dialogue_clip_uses_displayed_subtitle_snapshot(
    tmp_path: Path, source_files: tuple[Path, Path], renderer: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    video, subtitle = source_files
    displayed = read_srt(subtitle)
    subtitle.write_text("已在选择期间更改的内容", encoding="utf-8")
    reader = Mock(side_effect=AssertionError("snapshot export must not read the file"))
    monkeypatch.setattr(quote_clips, "_read_dialogue_subtitles", reader)
    output_srt = tmp_path / "clip.srt"

    result = export_dialogue_clip(
        video, subtitle, "目标", tmp_path / "clip.mp4", output_srt,
        match_number=1, cues=iter(displayed),
    )

    reader.assert_not_called()
    assert result["match"] == {
        "index": 1, "start": 1.5, "end": 2.0, "text": "目标对话",
    }
    assert read_srt(output_srt) == [SubtitleCue(0.0, 0.5, "目标对话")]
    assert renderer.call_args.args[1] == displayed


def test_dialogue_clip_cli_keeps_displayed_subtitle_snapshot_during_prompt(
    tmp_path: Path,
    source_files: tuple[Path, Path],
    renderer: Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    video, subtitle = source_files
    changed_text = "1\n00:00:00,500 --> 00:00:01,000\n选择期间更新的台词\n"

    def select_first_match(prompt: str) -> str:
        assert "1–2" in prompt
        subtitle.write_text(changed_text, encoding="utf-8")
        return "1"

    monkeypatch.setattr("builtins.input", select_first_match)
    output_video = tmp_path / "selected.mp4"
    output_srt = tmp_path / "selected.srt"

    result = cli.main(
        [
            "dialogue-clip",
            str(video),
            "--subtitles",
            str(subtitle),
            "目标",
            "--output",
            str(output_video),
            "--subtitle-output",
            str(output_srt),
        ]
    )

    assert result == 0
    assert "原字幕序号 2" in capsys.readouterr().out
    assert subtitle.read_text(encoding="utf-8") == changed_text
    assert read_srt(output_srt) == [SubtitleCue(0.0, 0.5, "目标对话")]
    renderer.assert_called_once()
    assert renderer.call_args.kwargs == {"start": 1.5, "end": 2.0}

