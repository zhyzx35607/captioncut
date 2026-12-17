import pytest

from captioncut.subtitles import ASS_PRESETS, SubtitleCue, export_ass


def test_export_ass_writes_utf8_v4_plus_file_and_creates_parent_directories(tmp_path):
    output = tmp_path / "nested" / "captions.ass"
    cues = [SubtitleCue(1.234, 2.346, "你好\n世界")]

    result = export_ass(cues, output)
    content = output.read_text(encoding="utf-8")

    assert result == output
    assert content.startswith(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n"
    )
    assert "[V4+ Styles]" in content
    assert "[Events]" in content
    assert (
        "Dialogue: 0,0:00:01.23,0:00:02.35,Caption,,0,0,0,,"
        "{\\an5\\pos(960,994)}你好\\N世界"
    ) in content


def test_export_ass_applies_preset_and_custom_font_size(tmp_path):
    output = tmp_path / "outline.ass"

    export_ass([SubtitleCue(0, 1, "caption")], output, preset="outline", font_size=52)

    assert (
        "Style: Caption,Arial,52,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        in output.read_text(encoding="utf-8")
    )
    assert ASS_PRESETS["outline"]["outline"] == 2.5


@pytest.mark.parametrize(
    ("position", "expected_y"),
    [("bottom", 994), ("center", 540), ("top", 86), (25, 270), (75.5, 815)],
)
def test_export_ass_supports_named_and_numeric_vertical_positions(tmp_path, position, expected_y):
    output = tmp_path / "position.ass"

    export_ass([SubtitleCue(0, 1, "caption")], output, position=position)

    assert f"{{\\an5\\pos(960,{expected_y})}}caption" in output.read_text(encoding="utf-8")


def test_export_ass_escapes_ass_override_syntax_and_normalizes_newlines(tmp_path):
    output = tmp_path / "escaped.ass"

    export_ass([SubtitleCue(0, 1, "literal \\ {tag}\r\nnext")], output)

    assert r"literal \\ \{tag\}\Nnext" in output.read_text(encoding="utf-8")


def test_export_ass_preserves_nonblank_text_spacing(tmp_path):
    output = tmp_path / "spacing.ass"

    export_ass([{"start": 0, "end": 1, "text": "  keep surrounding spaces  "}], output)

    assert r"{\an5\pos(960,994)}  keep surrounding spaces  " in output.read_text(encoding="utf-8")


@pytest.mark.parametrize("font_size", [0, 301, 12.5, True, float("inf"), "large"])
def test_export_ass_rejects_invalid_font_size(tmp_path, font_size):
    with pytest.raises(ValueError, match="字号"):
        export_ass([], tmp_path / "invalid.ass", font_size=font_size)


@pytest.mark.parametrize("position", [-1, 100.1, float("nan"), float("inf"), True, "middle"])
def test_export_ass_rejects_invalid_position(tmp_path, position):
    with pytest.raises(ValueError, match="位置"):
        export_ass([], tmp_path / "invalid.ass", position=position)


def test_export_ass_rejects_unknown_preset_and_invalid_cues(tmp_path):
    output = tmp_path / "invalid.ass"

    with pytest.raises(ValueError, match="预设"):
        export_ass([], output, preset="unknown")
    with pytest.raises(ValueError, match="时间"):
        export_ass([{"start": 2, "end": 1, "text": "caption"}], output)
    with pytest.raises(ValueError, match="不能为空"):
        export_ass([{"start": 0, "end": 1, "text": " "}], output)
