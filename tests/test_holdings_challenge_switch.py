"""A new directional test can leave a specific alternative-only result unchallenged."""
from dataclasses import replace
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_portfolio_tests as journal
from src.holdings_challenge_switch import from_context, regions
from src.holdings_explanation_ranges import Predictions
from test_holdings_business_review import _table
from test_holdings_decision_memory import _inputs
from test_holdings_fundamentals import KEY


def _changes():
    context = _inputs()["context"]
    old = journal.Link(*KEY, "Owner", "Revenue rises QoQ.", "2025-04-01", "2025-06-30")
    new = replace(old, start="2026-07-01", end="2026-09-30", test="Revenue falls YoY.")
    bases = from_context(context, old, new.start, new.end, new.test)
    return context, old, new, bases


def test_reversal_and_shifted_windows_preserve_exact_thresholds_and_prediction_endpoints():
    _, old, new, (absent, latest) = _changes()
    assert absent is None and latest.value == 130
    pair = Predictions("Revenues", "100", "130", "130", "140")
    spans = regions(old, new, (latest, latest), pair)
    assert [(s.label(), s.fit) for s in spans] == [
        ("[0 to 100)", "New only · Neither"), ("[100 to 130)", "New only · Original only"),
        ("Exactly 130", "Neither · Both"), ("(130 to 140]", "Earlier only · Alternative only"),
        ("Above 140", "Earlier only · Neither")]
    lower = replace(latest, value=Decimal(100))
    spans = regions(old, new, (lower, latest))
    assert [(s.fit, s.left, s.right) for s in spans] == [
        ("New only", True, True), ("Both", False, False), ("Earlier only", True, False)]
    assert spans[1].label() == "(100 to 130)" and spans[-1].label() == "At or above 130"
    assert replace(spans[-1], low=None, high=Decimal(0), right=True).label() == "At or below 0"
    assert not regions(old, new, (replace(lower, basis="SalesRevenueNet"), latest))
    assert not regions(old, new, (None, latest))


def _panel():
    import streamlit as st
    from src.holdings_challenge_switch import render
    render(st, *st.session_state.inputs)


def test_owner_sees_the_precise_warning_lost_and_no_overlay_when_original_basis_is_missing():
    context, old, new, bases = _changes()
    old = replace(old, test="Revenue rises YoY.")
    comparable = from_context(context, old, new.start, new.end, new.test)
    pair = Predictions("Revenues", "100", "130", "130", "140")
    app = AppTest.from_function(_panel)
    app.session_state.inputs = old, new, comparable, "switch", pair
    app.run()
    title = "What changes if I replace the challenge?"
    assert _table(app, title)[3] == ["(130 to 140]", "Earlier only", "Alternative only"]
    assert any("would miss a result" in t.value for t in app.text)
    app.session_state.inputs = replace(old, test="Revenue rises QoQ."), new, bases, "switch", pair
    app.run()
    assert not _table(app, title) and not any("would miss a result" in t.value for t in app.text)
