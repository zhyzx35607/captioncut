from types import SimpleNamespace

import pytest

from captioncut.subtitle_quality import (
    QualityIssue,
    TimelineIssue,
    check_subtitle_quality,
    check_subtitle_timeline,
)
from captioncut.subtitles import SubtitleCue


def test_quality_issues_report_types_and_original_cue_indexes_without_mutating_input():
    cues = [
        SubtitleCue(10, 11, "late"),
        SubtitleCue(0, 1, "early"),
        SubtitleCue(0.5, 1, "12345678901"),
    ]
    original_order = cues.copy()
    original = [(cue.start, cue.end, cue.text) for cue in cues]

    issues = check_subtitle_quality(cues)

    assert all(isinstance(issue, QualityIssue) for issue in issues)
    assert [
        (issue.kind, issue.cue_index, issue.related_cue_index) for issue in issues
    ] == [
        ("out_of_order", 2, 1),
        ("reading_speed", 3, None),
        ("overlap", 3, 2),
        ("gap", 1, 3),
    ]
    assert (issues[0].start, issues[0].end, issues[0].value) == (0, 1, 10)
    assert issues[0].threshold == 0
    assert issues[1].value == pytest.approx(22)
    assert issues[1].threshold == 20
    assert (issues[2].start, issues[2].end, issues[2].value) == (0.5, 1, 0.5)
    assert (issues[3].start, issues[3].end, issues[3].value) == (1, 10, 9)
    assert [(cue.start, cue.end, cue.text) for cue in cues] == original
    assert all(cue is original for cue, original in zip(cues, original_order))


def test_quality_thresholds_are_strict_at_the_boundary():
    cues = [
        SubtitleCue(0, 1, "12345678901234567890"),
        SubtitleCue(4, 5, "ok"),
    ]

    assert check_subtitle_quality(cues, gap_threshold=3, max_chars_per_second=20) == []


def test_nested_cues_use_the_furthest_end_for_real_gaps():
    cues = [
        SubtitleCue(0, 20, "outer"),
        SubtitleCue(1, 2, "inner"),
        SubtitleCue(3, 4, "inner two"),
        SubtitleCue(22, 23, "after"),
    ]

    gaps = [
        issue
        for issue in check_subtitle_quality(cues, gap_threshold=1.5)
        if issue.kind == "gap"
    ]

    assert [
        (issue.cue_index, issue.related_cue_index, issue.start, issue.end, issue.value)
        for issue in gaps
    ] == [(4, 1, 20, 22, 2)]


def test_quality_reports_input_order_descents_with_original_indexes_and_cue_range():
    cues = [
        SubtitleCue(8, 9, "first"),
        SubtitleCue(2, 4, "earlier"),
        SubtitleCue(3, 5, "chronological next"),
        SubtitleCue(1, 2, "earlier still"),
    ]

    issues = [
        issue for issue in check_subtitle_quality(cues) if issue.kind == "out_of_order"
    ]

    assert [
        (
            issue.cue_index,
            issue.related_cue_index,
            issue.start,
            issue.end,
            issue.value,
        )
        for issue in issues
    ] == [(2, 1, 2, 4, 6), (4, 3, 1, 2, 2)]


def test_zero_duration_cue_is_rejected_before_reading_speed_calculation():
    cue = SubtitleCue(0, 1, "text")
    cue.end = cue.start

    with pytest.raises(ValueError, match="positive duration"):
        check_subtitle_quality([cue])


def test_timeline_reports_order_overlaps_and_duration_without_mutating_cues():
    cues = [
        SubtitleCue(0, 4, "first"),
        SubtitleCue(1, 3, "nested"),
        SubtitleCue(0.5, 5, "backwards"),
    ]
    original = [(cue.start, cue.end, cue.text) for cue in cues]

    issues = check_subtitle_timeline(cues, media_duration=4.5)

    assert isinstance(issues, tuple)
    assert all(isinstance(issue, TimelineIssue) for issue in issues)
    assert [
        (issue.kind, issue.cue_index, issue.related_cue_index)
        for issue in issues
    ] == [
        ("out_of_order", 3, 2),
        ("overlap", 2, 1),
        ("overlap", 3, 1),
        ("overlap", 3, 2),
        ("beyond_duration", 3, None),
    ]
    assert (issues[-1].start, issues[-1].end) == (4.5, 5)
    assert [(cue.start, cue.end, cue.text) for cue in cues] == original
    with pytest.raises(AttributeError):
        issues[0].kind = "overlap"


def test_timeline_treats_touching_cues_and_exact_duration_as_valid():
    cues = [SubtitleCue(0, 1, "first"), SubtitleCue(1, 2, "second")]

    assert check_subtitle_timeline(cues, media_duration=2) == ()


@pytest.mark.parametrize("duration", [-1, float("inf"), float("nan"), "bad"])
def test_timeline_rejects_invalid_media_duration(duration):
    with pytest.raises(ValueError, match="media_duration"):
        check_subtitle_timeline([], media_duration=duration)


@pytest.mark.parametrize(
    "start,end",
    [(float("nan"), 1), (0, float("inf")), (1, 1), (2, 1)],
)
def test_timeline_rejects_invalid_cue_times(start, end):
    with pytest.raises(ValueError, match="cue 1"):
        check_subtitle_timeline(
            [SimpleNamespace(start=start, end=end, text="invalid")]
        )


def test_timeline_requires_an_iterable_of_cues():
    with pytest.raises(ValueError, match="iterable"):
        check_subtitle_timeline(None)
