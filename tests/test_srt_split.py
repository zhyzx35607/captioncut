import pytest

from captioncut.subtitles.srt import SubtitleCue
from captioncut.subtitles.split import split_cues_by_count


def test_split_cues_by_count_groups_evenly_and_preserves_cue_contents():
    cues = [
        SubtitleCue(0, 1, "第一条\n第二行"),
        SubtitleCue(2.5, 3.75, "第二条"),
        SubtitleCue(4, 5, "第三条"),
        SubtitleCue(6, 8, "第四条\n仍保留换行"),
    ]

    groups = split_cues_by_count(cues, 2)

    assert groups == [cues[:2], cues[2:]]
    assert all(
        grouped_cue is source_cue
        for group, source_group in zip(groups, (cues[:2], cues[2:]))
        for grouped_cue, source_cue in zip(group, source_group)
    )


def test_split_cues_by_count_keeps_remainder_in_final_group():
    cues = [SubtitleCue(index, index + 1, f"字幕{index}") for index in range(5)]

    assert split_cues_by_count(cues, 2) == [cues[:2], cues[2:4], cues[4:]]


def test_split_cues_by_count_returns_empty_list_for_empty_input():
    assert split_cues_by_count([], 3) == []


@pytest.mark.parametrize("cues_per_file", [True, False, 1.5, "2", None])
def test_split_cues_by_count_rejects_non_integer_sizes(cues_per_file):
    with pytest.raises(TypeError):
        split_cues_by_count([], cues_per_file)


@pytest.mark.parametrize("cues_per_file", [0, -1])
def test_split_cues_by_count_rejects_non_positive_sizes(cues_per_file):
    with pytest.raises(ValueError):
        split_cues_by_count([], cues_per_file)
