"""Research-only changes to exposed stock weight, with unknown models held consistent."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_candidate_rates import bands
from test_holdings_business_review import _widget, _table
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_rate_revisions import _versions


def test_whole_basis_point_intervals_keep_unknowns_correlated_across_the_same_comparison():
    values = dict(HIGH=25, LOW=25, UNKNOWN=50)
    flags = dict(HIGH=0, LOW=None, NEW=11)
    early, late = bands(values, flags, "NEW", "UNKNOWN", 15, 20)
    assert (early.start, early.end, early.before, early.after, early.change) == (0, 10, (25, 75), (25, 60), (-15, 0))
    assert (late.start, late.end, late.before, late.after, late.change) == (11, 20, (25, 75), (40, 75), (0, 15))
    early, late = bands(values, flags, "NEW", "HIGH", 25, 11)
    assert early.change == (-25, -25) and late.change == (0, 0) and late.start == late.end
    row, = bands(values, flags, "NEW", "LOW", 12, 0)
    assert row.before == row.after and row.change == (0, 0)
    with pytest.raises(ValueError, match="cannot supply"):
        list(bands(values, flags, "NEW", "HIGH", Decimal("25.0001"), 20))
    tiny = list(bands({"A": 1, "B": 2}, {"A": 1, "C": 0}, "C", "A", Fraction(100, 3), 2))
    assert tiny[0].after == (Fraction(100, 3), 100)


def _panel():
    import streamlit as st
    from src.holdings_candidate_rates import render
    from src.holdings_watchlist_fit import WatchlistResearch
    data = st.session_state.data
    records = {k: WatchlistResearch(None, "", tuple(v), data["inventories"][k], coverage=data["coverage"][k])
               for k, v in data["history"].items()}
    tracked = {k: (company,) for k, company in zip(records, data["issuers"], strict=True)}
    render(st, data["profile"], tracked, next(iter(records)), records, data["checks"], data["now"], "research",
           pair=st.session_state.get("pair"))


def test_watchlist_model_thresholds_and_weight_bounds_require_distinct_evidence(basket):
    data = _versions(basket)
    data["profile"] = replace(data["profile"], positions=data["profile"].positions[1:])
    original = deepcopy(data)
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = data
    app.run().checkbox[0].check().run()
    _widget(app.number_input, "EV decline to flag for this comparison (%)").set_value(15.)
    _widget(app.number_input, "Common cut to terminal growth (bp)").set_value(0).run()
    title = "Candidate and holding sensitivity thresholds"
    candidate, held = _table(app, title)
    assert candidate[0] == "AAA" and held[0] == "BBB"
    assert int(candidate[-1].split()[0]) < 100 < int(held[-1].split()[0])
    _widget(app.selectbox, "Holding to compare at equal stock value").select("BBB").run()
    _widget(app.number_input, "Hypothetical AAA share of all stocks (%)").set_value(10.).run()
    path = "Stock value exposed under the same shock"
    assert [r[-1] for r in _table(app, path)] == ["0.00", "+10.00", "0.00"]
    assert _table(app, path)[1][3:5] == ["0.00% to 76.47%", "10.00% to 86.47%"]
    assert data == original
    data["checks"][data["profile"].positions[0].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, path) and _table(app, title)
    data["coverage"][next(iter(data["coverage"]))] = "Incomplete"
    app.run()
    assert not _table(app, title) and any("for the candidate" in c.value for c in app.caption)


def test_two_limits_can_force_one_split_or_eliminate_it_without_double_counting():
    from src.holdings_candidate_rates import Pair, combined
    from src.holdings_split_bounds import split_bounds
    values = dict(A=30, B=30, C=40)
    # Meeting AC <= 60 requires at least 10 from A. Keeping a flagged B at 20 requires at least 10 from B.
    bounds = split_bounds(values, "A", "B", 20, ({"A", "C"},), (False,), 60, ("Demand",))
    pair = Pair("A", "B", Decimal(10), bounds, values, "2026-10-30", ())
    early, middle, late = combined(pair, {"A": 20, "B": 0, "C": None, "NEW": 10}, "NEW", 20, 20)
    assert early[4].first_label == early[5].first_label == "10.00%" and early[-1] == "Within both"
    assert early[2:4] == ((20, 20), (-10, -10))
    assert middle[2:4] == ((40, 40), (10, 10)) and middle[-1] == "Outside limits"
    assert not middle[4].feasible and not late[4].feasible
    assert pair.effect({"A", "C"}, False) == -10
    unknown, = combined(pair, {"A": None, "C": None, "NEW": 0}, "NEW", 0, 25)
    assert unknown[2:4] == ((20, 40), (10, 20)) and unknown[-1] == "Depends on unknowns"
    assert unknown[4].feasible and not unknown[5].feasible


def test_reviewed_pair_is_only_reused_at_the_exact_held_close(basket):
    from src.holdings_candidate_rates import Pair
    from src.holdings_shared_theses import _prices
    from src.holdings_split_bounds import split_bounds
    data = _versions(basket)
    data["profile"] = replace(data["profile"], positions=data["profile"].positions[1:])
    values, day = _prices(data["profile"], data["checks"], data["now"])
    members = {"BBB", "CCC"}
    bounds = split_bounds(values, "BBB", "CCC", 10, (members,), (False,), 35, ("Demand",))
    pair = Pair("BBB", "CCC", Decimal(4), bounds, values, day, (("Demand", members, False),))
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = data
    app.session_state.pair = pair
    app.run().checkbox[0].check().run()
    _widget(app.number_input, "EV decline to flag for this comparison (%)").set_value(15.)
    _widget(app.number_input, "Common cut to terminal growth (bp)").set_value(0).run()
    _widget(app.checkbox, "Check the same two-holding split against both limits").check().run()
    _widget(app.number_input, "Maximum stock weight flagged under the rate shock (%)").set_value(9.).run()
    title = "Splits meeting both business and rate limits"
    assert _table(app, "Business exposure changes for my split") == [["Demand", "−10.00"]]
    rows = _table(app, title)
    assert rows[1][2:4] == ["+4.00 to +10.00", "Outside limits"] and rows[1][-2:] == ["None", "None"]
    app.session_state.pair = replace(pair, day="2026-01-12")
    app.run()
    assert not _table(app, title) and _table(app, "Candidate and holding sensitivity thresholds")
