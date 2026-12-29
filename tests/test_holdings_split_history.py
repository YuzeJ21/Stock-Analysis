"""Fixed quantities, two overlapping dependencies and fractional stock weights."""
from decimal import Decimal
from fractions import Fraction

import pytest

from src.holdings_split_bounds import split_bounds
from src.holdings_split_history import common, paths

DATES = [f"2025-01-{day:02}" for day in range(1, 23)]
VALUES = dict(A=30, B=30, C=40)
NAMES = ("Equipment", "Advertising")


def test_earlier_mix_can_make_the_single_possible_latest_split_infeasible():
    groups = (("A", "C", "A"), ("B", "C"))
    links = (False, False)
    last = split_bounds(VALUES, "A", "B", 20, groups, links, 60, NAMES)
    assert last.possible.low == last.possible.high == 10
    baskets = [dict(VALUES, A=60), *([VALUES] * 21)]
    rows = paths(DATES, [20]*22, baskets, "A", "B", Decimal("20"), groups, links)
    span = common(rows, last.possible, 60, links, False, NAMES, "A")
    assert not span.feasible and span.low == Fraction(110, 7) and span.high == 10
    assert "2025-01-01 · Equipment" in span.reason
    assert rows[0].value(10) == Fraction(200, 3) and rows[1].value(10) == 50
    assert rows[-1].value(10) == rows[-2].value(10) == 60


def test_unknown_link_uses_candidate_price_and_denominator_even_when_both_sources_are_outside():
    groups, links = (("C",),), (None,)
    last = split_bounds(VALUES, "A", "B", 20, groups, links, 60, NAMES[:1])
    rows = paths(DATES, [40, *([20]*21)], [VALUES]*22, "A", "B", 20, groups, links)
    assert rows[0].value(0) == Fraction(100, 3) and rows[1].value(20) == Fraction(200, 3)
    assert common(rows, last.possible, 60, links, False, NAMES, "A").uses_both
    span = common(rows, last.certain, 60, links, True, NAMES, "A")
    assert not span.feasible and "Every split" in span.reason
    with pytest.raises(ValueError):
        paths(DATES, [20]*22, [VALUES]*22, "A", "B", 61, groups, links)
