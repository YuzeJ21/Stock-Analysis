"""Simultaneous, session-only price assumptions on four synthetic stocks."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_analytics import analyze_holdings
from src.holdings_profile import Position
from src.holdings_scenarios import _scenario, scenario_concentration
from test_holdings_analytics import A, B, DAYS, TODAY, _check


STOCKS = (A, B, Position("CCC", "0000000003", 3), Position("DDD", "0000000004", 4))
MOVES = {p.identity: v for p, v in zip(STOCKS, ["-10", "+20", "0", "-5.25"])}


def _review(stocks=STOCKS, *, prices=(120, 45, 25, 100), day=TODAY, shock=-20):
    checks = {p.identity: dict(_check(p, [(str(day), price)]), last_split=None)
              for p, price in zip(stocks, prices)}
    return analyze_holdings(stocks, checks, today=TODAY, positions_as_of=DAYS[0], shock_pct=shock)


def test_different_moves_use_starting_weights_and_reconcile_at_constant_shares():
    result = _review()
    original = deepcopy(result)
    scenario = _scenario(result, dict(reversed(list(MOVES.items()))))
    assert result == original
    assert scenario["before"] == 1000 and scenario["after"] == 994
    assert scenario["change"] == -6 and scenario["return_pct"] == Decimal("-0.6")
    rows = scenario["rows"]
    assert [r["change"] for r in rows] == [-30, 45, 0, -21]
    assert [r["impact"] for r in rows] == [-3, Decimal("4.5"), 0, Decimal("-2.1")]
    assert [r["weight"] for r in rows] == [30, Decimal("22.5"), Decimal("7.5"), 40]
    assert float(rows[2]["new_weight"]) == pytest.approx(75 / 994 * 100)
    assert float(sum(r["new_weight"] for r in rows)) == pytest.approx(100)


def test_total_loss_has_no_end_weights_and_flat_portfolio_requires_explicit_zeroes():
    result = _review()
    flat = _scenario(result, dict.fromkeys(MOVES, "0"))
    assert flat["change"] == 0 and all(r["weight"] == r["new_weight"] for r in flat["rows"])
    loss = _scenario(result, dict.fromkeys(MOVES, "-100"))
    assert loss["after"] == 0 and loss["return_pct"] == -100
    assert all(r["new_weight"] is None for r in loss["rows"])
    mixed = _scenario(result, MOVES | {B.identity: "-100", A.identity: "+150"})
    assert mixed["rows"][1]["new_weight"] == 0 and mixed["rows"][0]["after"] == 750


def test_concentration_keeps_ties_explicit_and_limits_out_of_provisional_and_empty_cases():
    before = dict(AAA=Decimal(4), BBB=Decimal(3), CCC=Decimal(3))
    after = dict(AAA=Decimal(3), BBB=Decimal(3), CCC=Decimal(3))
    limits = {"largest": "35", "top_two": "66.67"}
    html = scenario_concentration(before, after, True, limits)
    assert "AAA + 1 of BBB, CCC (tied)" in html
    assert "1 of AAA, BBB, CCC (tied)" in html and "2 of AAA, BBB, CCC (tied)" in html
    assert "Back within limit 35.00%" in html and "Back within limit 66.67%" in html
    assert "limit" not in scenario_concentration(before, after, False, limits)
    assert not scenario_concentration(before, dict.fromkeys(after, 0), True, limits)
    assert not scenario_concentration(before, {"AAA": Decimal(3)}, True, limits)


def test_scenario_limit_crossing_uses_reranked_leaders_and_the_alert_rounding_boundary():
    before = dict(AAA=Decimal(40), BBB=Decimal("30.005"), CCC=Decimal("29.995"))
    after = dict(before, AAA=Decimal(20), BBB=Decimal("50.005"))
    limits = {"largest": "40"}
    html = scenario_concentration(before, after, True, limits)
    assert "Scenario limit crossings" in html and "Newly above 40.00%" in html
    # A weight of exactly 40.005% rounds to the saved limit.
    assert "50.00% · BBB · 40.00%" in html and "50.01% · BBB · 40.01%" in html
    assert "Within → above" in html
    reverse = scenario_concentration(after, before, True, limits)
    assert "Above → within" in reverse
    assert "49.99% · BBB · 40.01%" in reverse and "50.00% · BBB · 40.00%" in reverse
    assert "Scenario limit crossings" not in scenario_concentration(before, after, False, limits)
    assert "Scenario limit crossings" not in scenario_concentration(before, after, True, {"largest": "55"})


def test_scenario_limit_can_clear_then_return_between_two_above_endpoints():
    before = dict(AAA=Decimal(60), BBB=Decimal(30), CCC=Decimal(10))
    after = dict(before, AAA=Decimal(30), BBB=Decimal(60))
    html = scenario_concentration(before, after, True, {"largest": "50", "top_two": "80"})
    assert "Above at both ends 50.00%" in html and "Still above" not in html
    assert html.count("Above → within") == html.count("Within → above") == 1
    assert "33.31% · AAA · 50.01%" in html and "33.32% · AAA · 50.00%" in html
    assert "66.68% · BBB · 50.00%" in html and "66.69% · BBB · 50.01%" in html
    assert "Scenario limit crossings" not in scenario_concentration(before, after, True, {"largest": "44"})


def test_scenario_top_two_can_meet_the_limit_on_only_one_step_with_a_tie():
    before = dict(AAA=Decimal(4000), BBB=Decimal(5900), CCC=Decimal(100))
    after = dict(before, BBB=Decimal(100), CCC=Decimal(5900))
    html = scenario_concentration(before, after, True, {"top_two": "70"})
    assert html.count("Above → within") == html.count("Within → above") == 1
    assert html.count("50.00% · AAA + 1 of BBB, CCC (tied) · 70.00%") == 2
    assert "49.99% · AAA + BBB · 70.01%" in html and "50.01% · AAA + CCC · 70.01%" in html


@pytest.mark.parametrize("entry", ["", "   ", "NaN", "-100.01", "4.005", "15%", "1,000", "1e3", "inf", None])
def test_blank_invalid_or_ambiguous_moves_never_count_as_zero(entry):
    with pytest.raises(ValueError):
        _scenario(_review(), MOVES | {B.identity: entry})


def test_mismatched_issuer_or_partial_assumptions_cannot_be_used():
    missing = MOVES.copy()
    del missing[A.identity]
    for moves in (missing, missing | {(A.ticker, B.sec_cik): "-10"}, MOVES | {("EXTRA", A.sec_cik): "0"}):
        with pytest.raises(ValueError):
            _scenario(_review(), moves)


def _app():
    import streamlit as st
    from src.holdings_scenarios import render_portfolio_scenarios
    state = st.session_state
    render_portfolio_scenarios(st, state.result, confirmed=state.confirmed, revision=state.revision)


def _open(result=None):
    app = AppTest.from_function(_app, default_timeout=12)
    app.session_state["result"] = result or _review()
    app.session_state["confirmed"] = False
    app.session_state["revision"] = "synthetic-v1"
    app.run()
    assert not app.exception
    return app


def _fill(app):
    for field, value in zip(app.text_input, MOVES.values()):
        field.set_value(value)
    app.run()
    assert not app.exception


def _html(app):
    return "".join(node.proto.body for node in app.get("html"))


def test_no_prefill_partial_or_stale_output_and_clear_removes_the_scenario():
    app = _open()
    assert len(app.text_input) == 4 and not any(field.value for field in app.text_input)
    assert not _html(app)
    _fill(app)
    assert "−$6.00" in _html(app) and "$994.00" in _html(app) and "−0.60%" in _html(app)
    assert "Provisional" in _html(app) and str(TODAY) in _html(app) and "7.55%" in _html(app)
    app.text_input[2].set_value("").run()
    assert not _html(app)
    app.text_input[2].set_value("invalid").run()
    assert not _html(app) and "CCC" in app.warning[0].value and "invalid" not in app.warning[0].value
    app.text_input[2].set_value("0").run()
    assert "$994.00" in _html(app)
    app.button[0].click().run()
    assert not app.exception and not any(field.value for field in app.text_input) and not _html(app)


def test_tiny_surviving_position_is_distinct_from_losing_every_holding():
    from src.holdings_scenarios import _summary

    result = _review(prices=(120, 45, 25, .001))
    scenario = _scenario(result, dict.fromkeys(MOVES, "-100") | {STOCKS[-1].identity: "0"})
    html = _summary(scenario, str(TODAY), True)
    assert "$0.004" in html and "between −100% and −99.99%" in html
    assert "New weights are undefined" not in html
    assert "&lt;0.005%" in html and "100.00%" in html


def test_no_implied_weight_if_every_stock_loses_its_full_value():
    app = _open()
    for field in app.text_input:
        field.set_value("-100")
    app.run()
    assert not app.exception and "−100.00%" in _html(app)
    assert "New weights are undefined" in _html(app) and _html(app).count("—") == len(STOCKS)


def test_each_input_is_bound_to_the_entire_sheet_and_price_basis_but_not_the_uniform_shock():
    app = _open()
    _fill(app)
    app.session_state["result"] = _review(shock=10)
    app.run()
    assert "$994.00" in _html(app)
    for key, replacement in (
        ("result", _review(prices=(140, 45, 25, 100))),
        ("result", _review(prices=(140, 45, 25, 100), day=TODAY - timedelta(days=1))),
        ("result", _review((replace(A, shares=3), *STOCKS[1:]))),
        ("result", _review((replace(A, shares=3, sec_cik="0000000088"), *STOCKS[1:]))),
        ("confirmed", True),
        ("revision", "synthetic-v2"),
    ):
        app.session_state[key] = replacement
        app.run()
        assert not app.exception and len(app.text_input) == 4
        assert not _html(app) and not any(field.value for field in app.text_input)
        _fill(app)
        assert _html(app)


def test_missing_or_unverified_prices_and_split_history_disable_scenarios():
    checks = {p.identity: _check(p, [(str(TODAY), 100)]) for p in STOCKS}
    unknown_split = analyze_holdings(STOCKS, checks, today=TODAY, positions_as_of=DAYS[0])
    checks[A.identity]["split_review_date"] = DAYS[-2]
    pending_split = analyze_holdings(STOCKS, checks, today=TODAY, positions_as_of=DAYS[0])
    changed = _review()
    changed["positions"][1]["value"] = None
    for result in (_review(prices=(120, 45, 25)), unknown_split, pending_split, changed,
                   dict(_review(), historical=True), dict(_review(), history_unverified=True),
                   dict(_review(), positions_as_of=str(TODAY + timedelta(days=1)))):
        with pytest.raises(ValueError):
            _scenario(result, MOVES)
        app = _open(result)
        assert app.caption and not app.text_input and not _html(app)
