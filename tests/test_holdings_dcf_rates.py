"""Common rate shocks use verified positive cash flows and a complete stock denominator."""
from copy import deepcopy
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress, first_crossing
from test_holdings_business_review import _table, _widget
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_sales_progress import _capture_dcf
from test_holdings_valuation import PEER_NOW


def _data(basket):
    data = deepcopy(basket)
    data["profile"] = replace(data["profile"], confirmed=True)
    for i, (key, saves) in enumerate(data["history"].items()):
        data["checks"][key].update(filing_success_at=data["inventories"][key]["observed_at"])
        if i < 3:
            saves[:] = [_capture_dcf(saves[0]["context"], (.2, .3, -.1)[i])]
    return {k: data[k] for k in ("issuers", "profile", "history", "checks", "inventories", "coverage")} | dict(
        incomplete=set(), now=PEER_NOW)


def _model(basket, i=0):
    data = _data(basket)
    context = data | {"issuers": {(s.ticker, s.sec_cik): s for s in data["issuers"]}}
    key = data["profile"].positions[i].identity
    case, reason = verified_dcf(key, data["history"][key], context, {}, "v1")
    assert not reason
    return case


def test_numerator_is_fixed_and_explicit_forecast_discount_and_terminal_effects_reconcile(basket):
    case = _model(basket)
    old = deepcopy(case)
    scenario = stress(case, 100, 50)
    flows = case.model["projected_fcfs"]
    yearly = sum(f / 1.11**i for i, f in enumerate(flows, 1))
    terminal = flows[-1] * 1.015 / (.11-.015) / 1.11**len(flows)
    assert scenario.ending == pytest.approx(yearly + terminal)
    assert scenario.explicit + scenario.terminal_rate + scenario.terminal_growth == pytest.approx(
        scenario.ending - case.model["enterprise_value"])
    assert scenario.terminal_rate < 0 and scenario.terminal_growth < 0 and scenario.explicit < 0
    assert stress(case, 0, 0).drop == 0 and case == old


def test_minimum_whole_basis_point_and_unsupported_terms(basket):
    case = _model(basket)
    threshold = first_crossing(case, 50, 15)
    assert stress(case, threshold, 50).drop >= 15 > stress(case, threshold-1, 50).drop
    assert first_crossing(case, 100, 1) == 0
    assert first_crossing(case, 0, 99) is None
    assert stress(case, 1000, 400).wacc == .2 and stress(case, 1000, 400).growth == -.02
    for rise, cut in [(1001, 0), (1, 401), (-1, 0), (0, -1)]:
        with pytest.raises(ValueError):
            stress(case, rise, cut)
    with pytest.raises(ValueError):
        stress(_model(basket, 2), 1, 0)


def _panel():
    import streamlit as st
    from src.holdings_dcf_rates import render_rates
    render_rates(st, **st.session_state.data)


def test_exposure_never_renormalizes_uncovered_holdings_and_bad_price_leaves_models_intact(basket):
    app = AppTest.from_function(_panel, default_timeout=15)
    data = _data(basket)
    original = deepcopy(data)
    app.session_state.data = data
    app.run()
    title = "Common rate stress on saved DCFs"
    weights = "Stock weights by model sensitivity"
    assert not _table(app, title)
    def apply_shock():
        for label, value in [("Increase in WACC (bp)", 150), ("Cut to terminal growth (bp)", 50),
                             ("Flag EV declines of at least (%)", 10.)]:
            _widget(app.number_input, label).set_value(value)
        app.run()

    apply_shock()
    assert [r[0] for r in _table(app, title)] == ["AAA", "BBB"]
    rows = _table(app, weights)
    assert [r[-1] for r in rows] == ["35.00%", "0.00%", "65.00%"]
    assert "CCC" in rows[-1][1] and "DDD" in rows[-1][1]
    assert data == original
    _widget(app.selectbox, "Trace a model’s change in value").select("BBB").run()
    assert _table(app, "Rate effects for BBB") and len(app.get("link_button")) == 1
    key = data["profile"].positions[0].identity
    data["incomplete"].add(key)
    app.run()
    assert not _table(app, title) and all(w.value is None for w in app.number_input)
    apply_shock()
    assert [r[0] for r in _table(app, title)] == ["BBB"]
    assert _table(app, weights)[0][-1] == "20.00%"
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, weights) and _table(app, title)
