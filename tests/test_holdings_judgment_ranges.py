"""Separate range disagreements from mistakes and show only dated results to the optional local selector."""
from dataclasses import replace
import json

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_judgment_ranges import assess
from test_holdings_business_review import _table, _widget
from test_holdings_decision_memory import _inputs, _panel
from test_holdings_fundamentals import KEY
from test_holdings_judgment_history import _pair


def _kept(context, basis="Revenues", top="110"):
    plan, kept = _pair(context)
    pair = Predictions(basis, "90", top, "120", "132")
    plan = journal.RangeInvestigation(**vars(plan), predictions=(pair,))
    result = journal.observe(plan, plan.links[0], **context)
    return plan, replace(kept, plan=journal.reference(plan), evidence=result.evidence, reading=result.reading)


def _history():
    from types import SimpleNamespace
    import streamlit as st
    from src.holdings_portfolio_test_ui import _scope
    from src.holdings_judgment_history import render_history
    render_history(st, st.session_state.plans, st.session_state.latest, st.session_state.context,
                   _scope("tests"), SimpleNamespace(revision="1"))


def test_kept_view_only_counts_on_original_basis_and_unchanged_sources_after_the_filing():
    context = _inputs()["context"]
    plan, kept = _kept(context)
    row = assess(plan, kept, context)
    assert row.gap == 10 and row.question == "Kept despite alternative fit"
    boundary = assess(*_kept(context, top="120"), context)
    assert boundary.fit == "Both" and boundary.gap == 0 and boundary.question == "No distinction"
    assert assess(*_kept(context, basis="SalesRevenueNet"), context).gap is None
    assert assess(plan, replace(kept, saved_at="2025-07-30T15:00:00Z"), context).gap is None
    assert assess(plan, replace(kept, reading="Earlier content."), context).gap is None
    assert assess(plan, replace(kept, plan="a"*64), context) is None


def test_review_against_alternative_includes_rechecked_follow_up_and_excludes_decision_text(monkeypatch):
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: calls.append(json.loads(raw)) or "B timing")
    context = _inputs()["context"]
    plan, kept = _kept(context)
    app = AppTest.from_function(_history)
    app.session_state.plans, app.session_state.latest = journal._index((plan, kept))
    app.session_state.context = context
    app.run()
    _widget(app.checkbox, "Which judgments went against my predictions?").check().run()
    row, = _table(app, "My judgments and original predictions")
    assert row[-2:] == ["Alternative only", "Kept despite alternative fit"]
    assert any("What independent evidence" in t.value for t in app.text)
    assert any("challenge occurred twice" in t.value for t in app.text) and not calls
    _widget(app.button, "Ask this Mac for a counterquestion").click().run()
    assert not app.exception and any("Question for result B" in t.value for t in app.text)
    payload, = calls
    assert [p["date"] for p in payload["passages"]] == ["2025-08-01", "2025-11-03"]
    assert all(text not in str(payload) for text in (kept.reason, kept.note, kept.position, "FICT", "https"))
    app.session_state.context = dict(context, incomplete={KEY})
    app.run()
    assert _table(app, "My judgments and original predictions")[0][-1] == "Recheck evidence"
    assert not any("Question for result B" in t.value for t in app.text)
    assert not any("counterquestion" in b.label for b in app.button) and len(calls) == 1


def test_repeating_the_prior_miss_on_a_new_explanation_is_a_sensitivity_only():
    inputs = _inputs()
    plan, kept = _kept(inputs["context"])
    plans, latest = journal._index((plan, kept))
    future = replace(inputs["links"][0], test=plan.links[0].test)
    pair = Predictions("Revenues", "110", "140", "150", "160")
    inputs.update(plans=plans, history=latest, links=[future], predictions=(pair,))
    app = AppTest.from_function(_panel)
    app.session_state.inputs = inputs
    app.run().checkbox[0].check().run()
    assert not app.exception and any("$150.00 · Alternative only" in t.value for t in app.text)
    app.session_state.inputs = dict(inputs, predictions=(replace(pair, basis="SalesRevenueNet"),))
    app.run()
    assert not app.exception and not any("If the same miss repeated" in t.value for t in app.text)
    assert any("reporting definitions differ" in c.value for c in app.caption)
    assert app.session_state.inputs["history"] == latest
