"""Daily should not wait for a calendar deadline after both verified 10-Qs have already arrived."""
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_filed_warnings import signal
from src.holdings_profile import load_position_profile
from src.holdings_thesis_filings import FiledTest
from test_holdings_business_review import _table, _widget
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_shared_confidence import _shared


def test_two_misses_do_not_require_a_directional_warning_and_changed_reviews_are_excluded(
        tmp_path, portfolio, monkeypatch):
    plan, _ = _shared(tmp_path, portfolio, monkeypatch)
    entries = forecasts.expectations(tmp_path)[0]
    test = FiledTest("revenue", True, Decimal(100), Decimal(90), (), "",
                     prior_accepted_at="2024-11-01T10:00:00Z")
    obs = journal.Observation(test, "evidence", "Reported")
    readings = {e.ticker: (obs, None) for e in entries}
    paired = signal(plan, readings, entries)
    assert paired.misses == ("FICT", "MOCK") and not paired.challenges and not paired.quiet
    assert not signal(plan, readings, entries[:1])
    readings["FICT"] = obs, SimpleNamespace(evidence="old")
    assert not signal(plan, readings, entries)
    readings["FICT"] = obs, SimpleNamespace(evidence=obs.evidence)
    assert signal(plan, readings, entries).focus == plan.links[1].identity
    readings["MOCK"] = readings["FICT"]
    assert not signal(plan, readings, entries)
    rising = replace(obs, test=replace(test, after=Decimal(105)))
    readings = {e.ticker: (rising, None) for e in entries}
    assert not signal(plan, readings, [replace(e, review_usd="100") for e in entries])
    rows = [replace(entries[0], review_when="", review_usd=""), entries[1]]
    linked = signal(plan, readings, rows)
    assert linked.quiet == ("MOCK",) and linked.unruled == ("FICT",) and not linked.misses


def test_daily_surfaces_a_quiet_shared_challenge_before_due_and_routes_to_the_original(
        tmp_path, portfolio, monkeypatch):
    plan, ids = _shared(tmp_path, portfolio, monkeypatch, due="2027-01-15")
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    before = journal.load_tests(tmp_path, profile, _NOW)
    app = _open(tmp_path)
    title = "Linked forecast results"
    assert _table(app, title) == [["FICT, MOCK · Saved 2025-06-29T00:00:00 UTC", "2025-09-30",
                                  "Business warnings · FICT, MOCK / Quiet rule · FICT, MOCK"]]
    assert all(plan.event not in h.proto.body for h in app.get("html"))
    assert all(plan.event not in s for s in _widget(app.selectbox, "Investigate linked results").options)
    assert not any("portfolio test · 2027-01-15" in b.label for b in app.button)
    app.button(key="hp-reading-start").click().run()
    question = _widget(app.selectbox, "Research question")
    assert all(plan.event not in s and plan.question not in s for s in question.options)
    index = next(i for i, title in enumerate(question.options) if "Which linked results" in title)
    question.select_index(index).run()
    _widget(app.button, "Inspect linked results").click().run()
    assert not app.exception and _widget(app.selectbox, "Portfolio test").value == journal.reference(plan)
    assert any(plan.question in x.value for x in app.text)
    assert [r[-1] for r in _table(app, "Forecast review rules after the event")] == ["Missed by rule"]*2
    app.button(key="hp-reading-back").click().run()
    _widget(app.button, "Save place and pause").click().run()
    portfolio[1][ids[0]]["filing_comparison_incomplete"] = True
    _widget(app.button, "Review linked results for FICT").click().run()
    assert not app.exception and any("linked results changed" in msg.value for msg in app.warning)
    assert not _table(app, "Forecast review rules after the event")
    assert journal.load_tests(tmp_path, profile, _NOW) == before
