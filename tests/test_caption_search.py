from captioncut.caption_search import search_captions


def test_search_captions_matches_chinese_case_insensitively_and_ignores_blank_query():
    segments = [
        {"start": 0, "end": 1, "text": "第1章：Alice 开始"},
        {"start": 1, "end": 2, "text": "ALICE 继续"},
        {"start": 2, "end": 3, "text": "没有匹配词"},
    ]

    assert [match["index"] for match in search_captions(segments, "章")] == [0]
    assert [match["index"] for match in search_captions(segments, "alice")] == [0, 1]
    assert search_captions(segments, "  ") == []


def test_search_captions_sorts_by_start_stably_and_preserves_original_indices():
    segments = [
        {"start": 3, "end": 4, "text": "末尾 alpha"},
        {"start": 1, "end": 1.5, "text": "较早 ALPHA"},
        {"start": 1, "end": 1.75, "text": "同起点 Alpha"},
        {"start": 0.5, "end": 0.75, "text": "不匹配"},
    ]

    matches = search_captions(segments, "alpha")

    assert [match["index"] for match in matches] == [1, 2, 0]
    assert [(match["start"], match["end"]) for match in matches] == [
        (1, 1.5),
        (1, 1.75),
        (3, 4),
    ]
    assert [match["text"] for match in matches] == [
        "较早 ALPHA",
        "同起点 Alpha",
        "末尾 alpha",
    ]


def test_search_captions_casefolds_english_and_matches_multiline_chinese_text():
    segments = [
        {"start": 2, "end": 3, "text": "第一行中文\nALPHA 出现在第二行"},
        {"start": 1, "end": 2, "text": "中文内容\nalpha 出现在下一行"},
        {"start": 0, "end": 1, "text": "只有中文内容"},
    ]

    matches = search_captions(segments, "AlPhA")

    assert [match["index"] for match in matches] == [1, 0]
    assert [match["text"] for match in matches] == [
        "中文内容\nalpha 出现在下一行",
        "第一行中文\nALPHA 出现在第二行",
    ]
