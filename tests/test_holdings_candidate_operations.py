"""An unheld company and its references can respond differently to the same operating pressure."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_candidate_operations as ops
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data
from test_holdings_portfolio_valuation import basket as basket


def _compare(basket):
    data = _data(basket)
    data["issuers"] = {(s.ticker, s.sec_cik): s for s in data["issuers"]}
    data["profile"] = replace(data["profile"], positions=data["profile"].positions[1:])
    return data


def test_combined_stress_reprices_normalized_growth_and_checks_the_reverse_solution(basket):
    data = _compare(basket)
    candidate, held, *_ = data["history"]

    def run(key, growth, margin):
        return ops.simulate(key, data["history"][key], data, {}, "v1", growth, margin)

    new = run(candidate, 300, 200)
    old = run(held, 300, 200)
    assert new.inputs["revenue_growth"] == .1 and new.path[0] == pytest.approx(.058)
    recalculated = ops.simulate(candidate, data["history"][candidate], data, {}, "v1", 300, 200, mode=ops.ENTERED)
    assert recalculated.path == new.recalculated and recalculated.inputs["revenue_growth"] == .07
    assert recalculated.growth_only > recalculated.initial
    assert new.growth_only < new.initial and new.final == new.growth_only * Fraction(9, 10)
    assert new.final < new.margin_only
    required, issue = new.matching_margin(old)
    assert not issue and float(required) == pytest.approx(.2 * 28/30)
    assert new.change < old.change
    assert run(candidate, 0, 200).change == Fraction(-1, 10)
    for inputs in ((0, 2000), (6100, 0), (-1, 0)):
        with pytest.raises(ValueError):
            run(candidate, *inputs)
    data["history"][candidate].append(deepcopy(data["history"][candidate][0]))
    with pytest.raises(ValueError, match="unambiguously"):
        run(candidate, 300, 200)


def _panel():
    import streamlit as st
    from src.holdings_candidate_operations import render
    from src.holdings_watchlist_fit import WatchlistResearch

    data = st.session_state.data
    records = {k: WatchlistResearch(None, "", tuple(saves), data["inventories"][k], coverage=data["coverage"][k])
               for k, saves in data["history"].items()}
    watchlist = {k: (issuer,) for k, issuer in data["issuers"].items()}
    render(st, data["profile"], watchlist, next(iter(records)), records, data["checks"], data["now"], "case")


def test_equal_stock_comparison_boundaries_and_unknowns_do_not_require_candidate_prices(basket):
    data = _compare(basket)
    candidate, held, *_ = data["history"]
    data["checks"][candidate]["price_status"] = "stale"
    original = deepcopy(data)
    app = AppTest.from_function(_panel, default_timeout=20)
    app.session_state.data = data
    app.run()
    _widget(app.checkbox, ops.OPEN).check().run()
    _widget(app.number_input, "Cut to revenue growth (bp)").set_value(0)
    _widget(app.number_input, "Cut to FCFF margin (bp)").set_value(200).run()
    assert [r[-1] for r in _table(app, ops.TITLE)] == ["−10.00%", "−6.67%"]
    assert _table(app, ops.COMPARE) == [["BBB", "−3.33 pp", "18.67%", "−0.67 pp"]]
    _widget(app.number_input, "Flag modeled EV declines of at least (%)").set_value(10.)
    _widget(app.number_input, "Hypothetical AAA weight for the operating test (%)").set_value(10.).run()
    assert _table(app, ops.WEIGHT) == [
        ["BBB", "0.00% to 76.47%", "10.00% to 86.47%", "+10.00"],
        ["CCC", "0.00% to 76.47%", "10.00% to 76.47%", "0.00 to +10.00"],
        ["DDD", "0.00% to 76.47%", "10.00% to 76.47%", "0.00 to +10.00"]]
    assert data == original
    data["checks"][held]["price_status"] = "stale"
    app.run()
    assert _table(app, ops.COMPARE) and not _table(app, ops.WEIGHT)
    data["coverage"][candidate] = "Incomplete"
    app.run()
    assert not _table(app, ops.TITLE) and not _table(app, ops.COMPARE)
    data["profile"] = basket["profile"]
    app.run()
    assert not app.exception and not app.checkbox
