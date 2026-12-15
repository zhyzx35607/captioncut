import pytest

from captioncut.batch_caption_replace import apply_replacements, preview_replacements


def test_preview_returns_original_indices_and_replaces_every_occurrence():
    segments = [
        {"start": 0, "end": 1, "text": "没有命中"},
        {"start": 1, "end": 2, "text": "剪影与剪影"},
        {"start": 2, "end": 3, "text": "剪影之外"},
    ]

    assert preview_replacements(segments, "剪影", "剪映") == [
        {
            "index": 1,
            "start": 1,
            "end": 2,
            "before": "剪影与剪影",
            "after": "剪映与剪映",
        },
        {
            "index": 2,
            "start": 2,
            "end": 3,
            "before": "剪影之外",
            "after": "剪映之外",
        },
    ]


def test_apply_changes_only_selected_matches_and_preserves_input():
    segments = [
        {"start": 0, "end": 1, "text": "剪影", "speaker": "甲"},
        {"start": 1, "end": 2, "text": "保持不变", "speaker": "乙"},
        {"start": 2, "end": 3, "text": "剪影", "speaker": "丙"},
    ]
    original = [dict(segment) for segment in segments]

    updated, applied = apply_replacements(segments, "剪影", "剪映", [2, 2])

    assert [segment["text"] for segment in updated] == ["剪影", "保持不变", "剪映"]
    assert updated[2] == {"start": 2, "end": 3, "text": "剪映", "speaker": "丙"}
    assert [match["index"] for match in applied] == [2]
    assert segments == original
    assert updated[0] is not segments[0]


def test_apply_allows_empty_replacement_to_delete_matched_text():
    segments = [{"start": 0, "end": 1, "text": "去掉这个词"}]

    updated, applied = apply_replacements(segments, "这个", "", [0])

    assert updated[0]["text"] == "去掉词"
    assert applied[0]["after"] == "去掉词"


def test_preview_requires_text_replacement_and_subtitle_text():
    with pytest.raises(TypeError, match="替换内容"):
        preview_replacements([], "查找", None)
    with pytest.raises(TypeError, match="第 1 条字幕文本"):
        preview_replacements([{"start": 0, "end": 1, "text": None}], "查找", "替换")


@pytest.mark.parametrize(
    ("find", "error"),
    [("", ValueError), (None, TypeError), (3, TypeError)],
)
def test_preview_rejects_empty_or_non_text_search(find, error):
    with pytest.raises(error):
        preview_replacements([], find, "替换")


@pytest.mark.parametrize(
    ("selected", "error"),
    [([True], TypeError), (["0"], TypeError), ([-1], ValueError), ([1], ValueError)],
)
def test_apply_rejects_invalid_selected_indices(selected, error):
    segments = [{"start": 0, "end": 1, "text": "命中"}]

    with pytest.raises(error):
        apply_replacements(segments, "命中", "替换", selected)
