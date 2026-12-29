"""Prospective and retrospective fits of fictional estimates to two owner hypotheses."""
from dataclasses import replace
from datetime import date, timedelta

from src import holdings_expectations as forecasts, holdings_first_estimates as first
from src import holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_prediction_alignment import _matching, _range
from src.holdings_prediction_rules import alternatives, separating_rule, unflagged
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def _plan(key, start, end, clock):
    link = journal.Link(*key, "Company under review", "Revenue falls YoY.", start, end)
    bands = Predictions("Revenues", "100", "110", "125", "135")
    return journal.RangeInvestigation("Demand drift.", "Volume recovery.", (link,), str(int(end[:4])+1)+"-01-05",
                                      "d"*64, clock.isoformat(), ("Earlier reading.",), (bands,))


def test_point_and_interval_need_exact_basis_and_margin_is_never_tested_with_dollars():
    key = ENTRY.ticker, ENTRY.sec_cik
    plan = _plan(key, ENTRY.start, ENTRY.end, BEFORE)
    entry = replace(ENTRY, basis="Revenues", usd="120", low_usd="110", high_usd="125")
    assert _range(plan.predictions[0], entry) == "Both"
    assert len(list(_matching({"one": plan}, entry))) == 1
    for other in (ENTRY, replace(entry, basis="SalesRevenueNet"), replace(entry, start="2025-07-02")):
        assert not list(_matching({"one": plan}, other))
    margin = replace(plan, links=(replace(plan.links[0], test="Operating margin falls YoY."),))
    assert not list(_matching({"one": margin}, entry))


def test_review_conditions_keep_equality_quiet_and_intersect_all_original_ranges():
    around = Predictions("Revenues", "100", "110", "80", "120")
    left, right = alternatives(around)
    assert (left.label(), right.label()) == ("[80 to 100)", "(110 to 120]")
    def rule(when, amount):
        return replace(ENTRY, basis="Revenues", usd="100", review_when=when, review_usd=amount)
    assert unflagged(left, rule("Below", "100")) is None
    assert unflagged(right, rule("Above", "110")) is None
    assert unflagged(left, rule("Below", "90")).label() == "[90 to 100)"
    assert unflagged(right, rule("Above", "111")).label() == "(110 to 111]"
    assert separating_rule([around]) == "No single one-sided rule"
    above = replace(around, other_low="105")
    below = replace(around, other_high="100")
    assert separating_rule([above]) == "Above $110.00"
    assert separating_rule([below]) == "Below $100.00"
    assert separating_rule([replace(around, other_low="101", other_high="102")]) == "No alternative-only amounts"
    higher = Predictions("Revenues", "115", "117", "120", "130")
    assert separating_rule([above, higher]) == "No single one-sided rule"
    negative = Predictions("NetIncomeLoss", "-15", "5", "-30", "-15")
    assert separating_rule([negative]) == "Below −$15.00"


def test_preview_shows_a_gap_and_rechecks_new_matching_predictions_before_saving(tmp_path, portfolio, monkeypatch):
    profile, _, key, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    period = "2027-01-01", "2027-03-31"
    plan = _plan(key, *period, _NOW-timedelta(days=2))
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    first._save(tmp_path, profile.revision, None, None, key, *period, "Revenues", "106", "")
    app = _open(tmp_path)
    _section(app, "Financials")

    def run(action=None):
        if action:
            _widget(app.button, action).click()
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    _widget(app.text_input, "My expectation in full USD").input("120")
    _widget(app.text_input, "Lowest expected USD").input("110")
    _widget(app.text_input, "Highest expected USD").input("125")
    _widget(app.selectbox, "Revisit if reported amount is").select("Above")
    _widget(app.text_input, "Review threshold in full USD").input("125")
    run("Preview before locking")
    assert _table(app, "Distance to my explanation ranges") == [
        ["Original", "Above", "−$10.00"], ["Alternative", "Below", "+$5.00"]]
    assert any("Draft · USD 120 · Neither" in t.value and "Forecast interval · Both" in t.value for t in app.text)
    assert any("USD 106 · Original only" in t.value for t in app.text)
    assert _table(app, "FICT · Review gaps between explanations") == [
        ["Demand drift.", "[125 to 135]", "Exactly 125", "Yes", "No"]]
    assert any("Above $110.00" in t.value for t in app.text)
    second = replace(plan, event="Sales substitution.", saved_at=(_NOW-timedelta(hours=1)).isoformat())
    rev = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, rev, lambda fd, now: (second, second))
    run("Save my expectation")
    assert not forecasts.expectations(tmp_path)[0] and any("Preview" in w.value for w in app.warning)
    run("Preview before locking")
    assert any("Sales substitution." in t.value for t in app.text)
    run("Save my expectation")
    assert forecasts.expectations(tmp_path)[0][0].usd == "120"


def test_follow_a_change_in_fit_from_first_lock_to_reported_result(tmp_path, portfolio, monkeypatch):
    profile, _, key, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    plan = replace(_plan(key, ENTRY.start, ENTRY.end, BEFORE), review_by="2025-11-05")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(forecasts, "_now", lambda: BEFORE-timedelta(days=1))
    first._save(tmp_path, profile.revision, None, None, key, ENTRY.start, ENTRY.end, "Revenues", "110", "")
    monkeypatch.setattr(forecasts, "_now", lambda: BEFORE+timedelta(days=1))
    forecasts._save(tmp_path, tuple(p.identity for p in profile.positions), None, key, ENTRY.start, ENTRY.end,
                    "Revenues", "126", low_usd="118", high_usd="129", review_when="Above", review_usd="130")
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-05 ET").click().run()
    _widget(app.checkbox, "Which explanation did my forecasts fit?").check().run()
    title = "Forecasts and filings against the same explanations"
    assert _table(app, title)[0][1:] == ["Original only", "Alternative only", "Alternative only",
                                         "USD 130", "Alternative only"]
    assert any("First ·" in t.value and "Retrospective" in t.value for t in app.text)
    assert _widget(app.radio, "My judgment").value is None
    assert any("Only the alternative range fit the filing. The rule did not trigger." in t.value for t in app.text)
    portfolio[1][key]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, title)[0][-1].startswith("Unknown") and _table(app, title)[0][-2] == "—"
    assert not any("Only the alternative range fit the filing" in t.value for t in app.text)
