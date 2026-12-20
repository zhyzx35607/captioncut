import pytest

from captioncut.subtitles.readability import split_long_srt_lines


def test_split_long_srt_lines_leaves_short_cues_unchanged():
    content = (
        "1\r\n00:00:01,000 --> 00:00:02,000\r\nShort caption\r\n\r\n"
        "2\r\n00:00:03,000 --> 00:00:04,000\r\nAlready\r\nwrapped\r\n"
    )

    assert split_long_srt_lines(content, max_chars=13) == (content, 0)


def test_split_long_srt_lines_wraps_at_word_boundaries_without_losing_text():
    content = "1\n00:00:01,000 --> 00:00:02,000\none two three four five\n"

    wrapped, split_count = split_long_srt_lines(content, max_chars=8)

    assert wrapped == "1\n00:00:01,000 --> 00:00:02,000\none two \nthree \nfour \nfive\n"
    assert split_count == 1
    assert "".join(wrapped.splitlines()[2:]) == "one two three four five"


def test_split_long_srt_lines_only_changes_body_lines_across_multiple_cues():
    content = (
        "1\n00:00:01,000 --> 00:00:02,000\nA long caption here\n"
        "still fine\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\nA second long caption\n"
    )

    wrapped, split_count = split_long_srt_lines(content, max_chars=10)

    assert wrapped == (
        "1\n00:00:01,000 --> 00:00:02,000\nA long \ncaption \nhere\n"
        "still fine\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\nA second \nlong \ncaption\n"
    )
    assert split_count == 2
    assert wrapped.splitlines()[0:2] == content.splitlines()[0:2]
    assert "2\n00:00:03,000 --> 00:00:04,000\n" in wrapped


def test_split_long_srt_lines_hard_splits_words_and_preserves_final_eof():
    content = "1\n00:00:01,000 --> 00:00:02,000\nabcdefghij"

    wrapped, split_count = split_long_srt_lines(content, max_chars=4)

    assert wrapped == "1\n00:00:01,000 --> 00:00:02,000\nabcd\nefgh\nij"
    assert split_count == 1
    assert "".join(wrapped.splitlines()[2:]) == "abcdefghij"


@pytest.mark.parametrize("max_chars", [True, False, 1.5, "4", None])
def test_split_long_srt_lines_rejects_non_integer_limits(max_chars):
    with pytest.raises(TypeError):
        split_long_srt_lines("", max_chars=max_chars)


@pytest.mark.parametrize("max_chars", [0, -1])
def test_split_long_srt_lines_rejects_non_positive_limits(max_chars):
    with pytest.raises(ValueError):
        split_long_srt_lines("", max_chars=max_chars)
