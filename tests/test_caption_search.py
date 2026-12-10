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
