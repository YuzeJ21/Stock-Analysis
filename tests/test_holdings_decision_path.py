"""A prospective test, a changed challenge, and a separate later investigation."""
from dataclasses import replace

from streamlit.testing.v1 import AppTest

from src import holdings_portfolio_tests as journal
from src.holdings_decision_path import chronology, inspect
from src.holdings_explanation_ranges import Predictions
from test_holdings_business_review import _table, _widget
from test_holdings_decision_memory import _inputs
from test_holdings_fundamentals import KEY
from test_holdings_judgment_history import _pair
from test_holdings_portfolio_tests import _draft
from test_holdings_review_ui import _NOW, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def _path(context):
    first, decision = _pair(context, "Revenue falls YoY.")
    middle = decision.next_plan(first)
    link = middle.links[0]
    evidence = journal.observe(middle, link, **context)
    kept = replace(decision, plan=journal.reference(middle), evidence=evidence.evidence,
                   reading=evidence.reading, saved_at="2025-11-15T16:00:00Z", follow_up=())
    upcoming = replace(link, start="2027-01-01", end="2027-03-31", test="Net income falls YoY.")
    child = journal.RangeInvestigation("Demand recovered.", "Check price.", (upcoming,), "2027-05-06",
                                       journal.reference(kept), "2026-12-01T15:00:00Z", ("Earlier observations.",),
                                       (Predictions("NetIncomeLoss", "9", "14", "12", "20"),))
    return first, decision, kept, child


def test_only_current_explicit_links_support_an_original_condition_replay():
    context = _inputs()["context"]
    rows = _path(context)
    first, decision, kept, child = rows
    plans, reviews = journal._index(rows)
    key = journal.reference(child)
    steps = chronology(plans, reviews, key, KEY)
    assert [s.origin for s in steps] == ["First linked test", "Set at judgment", "Opened later"]
    results = inspect(steps, context)
    assert results[1].contrast == "Original only" and results[1].original.test.after == 130
    assert results[-1].issue == "Awaiting quarter"
    changed = replace(steps[0], review=replace(decision, evidence="b"*64))
    results = inspect((changed, *steps[1:]), context)
    assert results[0].issue and results[1].result and not results[1].original
    assert results[1].contrast == "Earlier evidence unavailable"
    assert not chronology(plans, reviews, key, ("OTHER", KEY[1]))
    superseded = replace(kept, saved_at="2026-12-02T12:00:00Z", evidence="c"*64)
    assert len(chronology(*journal._index((*rows, superseded)), key, KEY)) == 1
    assert len(chronology({key: child}, reviews, key, KEY)) == 1


def test_owner_sees_condition_drift_on_the_exact_later_result_and_can_reopen_the_original(
        tmp_path, portfolio, monkeypatch):
    profile, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    context = _inputs()["context"]
    first, decision, kept, child = _path(context)
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    for plan, entry in ((first, first), (first, decision), (decision.next_plan(first), kept), (child, child)):
        revision = journal.load_tests(tmp_path, profile, _NOW)[2]
        journal._append(tmp_path, profile.revision, revision, lambda fd, now: (plan, entry))
    original = journal.load_tests(tmp_path, profile, _NOW)
    app = AppTest.from_function(_draft, default_timeout=15)
    app.session_state.data = dict(root=tmp_path, profile=profile, **context)
    app.run().checkbox[0].check().run()
    _widget(app.selectbox, "Portfolio test").select(journal.reference(child)).run()
    _widget(app.checkbox, "How did my judgment and test change over time?").check().run()
    rows = _table(app, "FICT · Decision history for this explanation")
    assert rows[1][2:] == ["Test", "Revenue falls YoY.", "Opposite", "Keep my explanation", "Original only"]
    assert rows[2][1] == "Opened later" and rows[2][4] == "Awaiting quarter"
    selected = _widget(app.selectbox, "Review a step in this decision history")
    assert selected.value == 1
    assert len([w for w in app.get("link_button") if "Decision history" in w.proto.label]) == 3
    selected.select_index(0).run()
    _widget(app.button, "Open this earlier investigation").click().run()
    assert _widget(app.selectbox, "Portfolio test").value == journal.reference(first)
    assert not _table(app, "FICT · Decision history for this explanation")
    assert journal.load_tests(tmp_path, profile, _NOW) == original
