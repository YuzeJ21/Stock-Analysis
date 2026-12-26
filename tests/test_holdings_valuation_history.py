"""Saved valuation changes must be reproducible and scoped to the selected issuer."""
from copy import deepcopy
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_valuation_history import valuation_comparison
from src.online_research_context_store import _snapshot
from src.online_research_tools import run_online_scenario
from test_holdings_valuation import FICT, _source, _with_references, parameters

TODAY = date(2026, 12, 23)


def _case(**changes):
    context = _source()
    result = run_online_scenario(context, parameters() | changes)
    context.update(scenario=result, assumptions=result["assumptions"])
    return _snapshot(context)


def test_explain_saved_enterprise_value_difference_without_changing_any_input():
    a, b = _case(), _case(fcf_margin=.25, wacc=.11)
    original = deepcopy((a, b))
    report = valuation_comparison(FICT, a, b, today=TODAY)
    first, last = (v["context"]["scenario"]["enterprise_value"] for v in (a, b))
    assert report["enterprise_change"] == pytest.approx(last - first)
    assert report["revenue_effect"] == pytest.approx(0)
    assert report["input_effect"] == pytest.approx(last - first)
    assert "FCFF margin 20% → 25%" in report["inputs"] and "WACC 10% → 11%" in report["inputs"]
    assert (a, b) == original


@pytest.mark.parametrize("problem", ["different issuer", "changed EV", "missing", "future", "annual amendment"])
def test_no_change_is_asserted_for_unverified_evidence(problem):
    a, b = _case(), _case(fcf_margin=.3)
    inventory = None
    today = TODAY
    if problem == "different issuer":
        b = _snapshot(dict(b["context"], sec_cik="0000001111"))
    elif problem == "changed EV":
        b["context"]["scenario"]["enterprise_value"] += 1
        b = _snapshot(b["context"])
    elif problem == "missing":
        b = _snapshot(_source())
    elif problem == "future":
        today = date(2020, 1, 1)
    else:
        from test_holdings_fundamentals import _amended, _context
        inventory = _context(_amended)["filing_inventory"]
    assert valuation_comparison(FICT, a, b, today=today, inventory=inventory)["enterprise_change"] is None


def test_revenue_and_model_input_effects_reconcile_in_the_displayed_order():
    from test_holdings_fundamentals import _context

    def higher_revenue(facts, filings):
        for row in facts["Revenues"]["units"]["USD"]:
            if row["end"] == "2025-12-31" and row["form"] == "10-K":
                row["val"] *= 2

    updated = _context(higher_revenue)
    result = run_online_scenario(updated, parameters() | {"fcf_margin": .3})
    updated.update(scenario=result, assumptions=result["assumptions"])
    report = valuation_comparison(FICT, _case(), _snapshot(updated), today=TODAY)
    assert report["revenue_effect"] == pytest.approx(report["before_ev"])
    assert report["input_effect"] == pytest.approx(report["before_ev"])
    assert report["after_ev"] == pytest.approx(3 * report["before_ev"])


def test_same_dated_pe_does_not_become_a_new_price_move():
    issuer, context = _with_references()
    saved = _snapshot(context)
    report = valuation_comparison(issuer, saved, saved, today=TODAY)
    assert report["pe_change"] is None
    assert report["earlier"]["peer"]["subject"]["multiple"] == 30


def test_only_forward_closes_on_the_same_earnings_basis_show_a_multiple_change():
    issuer, context = _with_references()
    latest = _snapshot(deepcopy(context))
    peers = context["peer_read_through"]
    for row in (peers["subject"], *peers["peers"]):
        row.update(price_date="2026-10-29", price_history_last_date="2026-10-29")
    context["price_context"].update(last_price_date="2026-10-29", close=25.)
    peers["subject"].update(price=25., multiple=25.)
    peers["premium_fraction"] = 0.
    earlier = _snapshot(context)
    assert valuation_comparison(issuer, earlier, latest, today=TODAY)["pe_change"] == 5
    assert valuation_comparison(issuer, latest, earlier, today=TODAY)["pe_change"] is None
    peers["subject"]["period_start"] = "2025-01-03"
    changed = valuation_comparison(issuer, _snapshot(context), latest, today=TODAY)
    assert changed["earlier"]["peer"] and changed["latest"]["peer"] and changed["pe_change"] is None


def _panel():
    from datetime import date
    import streamlit as st
    from src.holdings_valuation import render_holdings_valuation
    issuer = st.session_state.issuer
    key = issuer.ticker, issuer.sec_cik
    saved = st.session_state.saved
    render_holdings_valuation(st, (issuer,), {key: saved[0]}, history={key: saved},
                              today=date(2026, 12, 23))


def test_select_earlier_snapshot_and_reopen_exact_comparison():
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    latest, earlier, oldest = _case(fcf_margin=.27), _case(fcf_margin=.25), _case()
    app.session_state["saved"] = [latest, earlier, oldest]
    app.run()
    assert not app.exception
    next(b for b in app.selectbox if b.label == "Compare latest save with").select(oldest["snapshot_id"]).run()
    assert not app.exception and any("FCFF margin 20% → 27%" in c.value for c in app.caption)
    next(b for b in app.button if b.label == "Open both saved versions").click().run()
    assert app.query_params["research_baseline"] == [oldest["snapshot_id"]]
    assert app.query_params["research_snapshot"] == [latest["snapshot_id"]]


def test_a_statement_only_refresh_does_not_hide_the_previous_pair_or_change_the_active_model():
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    current = _snapshot(_source())
    later, earlier = _case(fcf_margin=.25), _case()
    app.session_state["saved"] = [current, later, earlier]
    app.run()
    assert not app.exception
    assert any("two reproducible" in c.value for c in app.caption)
    assert not any("Saved assumptions" in c.value for c in app.caption)
    next(x for x in app.selectbox if x.label == "Later valuation save").select(later["snapshot_id"]).run()
    assert not app.exception and any("FCFF margin 20% → 25%" in c.value for c in app.caption)
    assert any("Historical pair" in c.value for c in app.caption)
    assert not any("Saved assumptions" in c.value for c in app.caption)
    next(b for b in app.button if b.label == "Open both saved versions").click().run()
    assert app.query_params["research_baseline"] == [earlier["snapshot_id"]]
    assert app.query_params["research_snapshot"] == [later["snapshot_id"]]
