"""Synthetic joint funding examples, in percent of all current stock value."""
from decimal import Decimal
from fractions import Fraction

import pytest

from src.holdings_split_bounds import split_bounds


def test_intersection_forces_both_sources_and_unknown_link_can_eliminate_it():
    values = dict(A=30, B=30, C=40)
    groups = (("A", "C", "C"), ("B", "C"))
    names = ("Infrastructure", "Liquidity")
    args = values, "A", "B", 20, groups
    check = split_bounds(*args, (False, False), 60, names)
    assert check.outcome == "Within limit"
    assert check.possible == check.certain and check.certain.uses_both
    assert check.certain.first_label == check.certain.second_label == "10.00%"
    assert all(name in check.certain.reason for name in names)
    unknown = split_bounds(*args, (None, False), 60, names)
    assert unknown.outcome == "Depends on links" and unknown.possible == check.possible
    assert not unknown.certain.feasible and "Minimum exceeds maximum" in unknown.certain.reason
    assert split_bounds(*args, (True, False), 60, names).outcome == "No common split"
    tighter = split_bounds(*args, (False, False), Decimal("59.999999999999999999"), names)
    assert not tighter.possible.feasible and tighter.possible.first_label == "None"


def test_total_source_capacity_and_unknown_membership_affect_different_ends():
    values = dict(A=12, B=16, C=30, D=42)
    args = (({"A", "C"},), (None,), 55, ("Software",))
    result = split_bounds(values, "A", "B", 20, *args)
    assert result.outcome == "Some splits depend on links"
    assert result.possible.first_label == "4.00% to 12.00%"
    assert result.possible.second_label == "8.00% to 16.00%"
    assert "B capacity" in result.possible.reason and "A capacity" in result.possible.reason
    assert result.certain.first_label == "7.00% to 12.00%"
    assert result.certain.second_label == "8.00% to 13.00%"
    assert "Software" in result.certain.reason
    reverse = split_bounds(values, "B", "A", 20, *args)
    assert reverse.certain.first_label == result.certain.second_label
    assert reverse.certain.second_label == result.certain.first_label
    short = split_bounds(values, "A", "B", Decimal("28.00001"), *args)
    assert short.outcome == "Insufficient weight" and not short.possible.uses_both


def test_invariant_exposure_and_single_source_endpoints_are_distinct():
    values = dict(A=20, B=20, C=60)
    args = values, "A", "B", 20
    fixed = split_bounds(*args, ({"A", "B"}, {"C"}), (True, None), 60, ("Joint", "Outside"))
    assert "At limit for every split · Outside" in fixed.possible.reason
    assert not fixed.certain.feasible and "Over limit for every split · Outside" in fixed.certain.reason
    assert not split_bounds(*args, ({"A", "B"},), (True,), 39, ("Joint",)).possible.feasible
    single = split_bounds(*args, ({"A", "C"},), (False,), 60, ("Network",)).certain
    assert single.feasible and not single.uses_both
    assert single.first_label == "20.00%" and single.second_label == "0.00%"


def test_nonterminating_boundaries_and_invalid_inputs():
    values = dict(A=1, B=2)
    args = values, "A", "B", 100, ({"A", "B"},), (False,), 0, ("Both",)
    split = split_bounds(*args).certain
    assert split.low == split.high == Fraction(100, 3) and split.uses_both
    assert split.first_label == "≈33.3333%" and split.second_label == "≈66.6667%"
    assert split.low + (split.weight - split.high) == 100
    for index, replacement in ((0, dict(A=0, B=2)), (1, "B"), (2, "C"), (3, 0), (3, 101), (4, ({"D"},)),
                               (5, (1,)), (5, ()), (6, -1), (7, ())):
        with pytest.raises(ValueError):
            split_bounds(*args[:index], replacement, *args[index+1:])
