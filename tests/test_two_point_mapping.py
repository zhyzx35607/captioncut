import pytest

from captioncut.two_point_retiming import TwoPointMapping


def test_two_point_mapping_uses_linear_interpolation_and_extrapolation():
    mapping = TwoPointMapping(2, 3, 12, 15)

    assert mapping.scale == 1.2
    assert mapping.map_time(2) == 3
    assert mapping.map_time(7) == 9
    assert mapping.map_time(12) == 15
    assert mapping.map_time(17) == 21


@pytest.mark.parametrize(
    "anchors",
    [
        (-1, 0, 1, 2),
        (2, 3, 2, 4),
        (3, 3, 2, 4),
        (1, -1, 2, 3),
        (1, 2, 2, 2),
        (1, 2, 2, 1),
    ],
)
def test_two_point_mapping_rejects_invalid_anchor_order_or_times(anchors):
    with pytest.raises(ValueError):
        TwoPointMapping(*anchors)


@pytest.mark.parametrize("invalid_time", [float("nan"), float("inf"), float("-inf")])
def test_two_point_mapping_rejects_non_finite_times(invalid_time):
    with pytest.raises(ValueError):
        TwoPointMapping(invalid_time, 1, 2, 3)

    mapping = TwoPointMapping(1, 2, 3, 4)
    with pytest.raises(ValueError):
        mapping.map_time(invalid_time)
