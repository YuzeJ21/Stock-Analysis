"""A retrospective forecast comparison may use only earlier explanations and lock amounts."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_forecast_feedback import _score, reconstruct
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_earnings_review import _prior_year
from test_holdings_expectations import BEFORE, ENTRY, _held
from test_holdings_first_estimates import _open
from test_holdings_fundamentals import KEY, NOW, _context
from test_holdings_prediction_alignment import _plan
from test_holdings_profile import _load


def test_reconstruction_never_uses_later_plans_or_points_even_when_they_share_an_issuer_and_timestamp():
    a = _plan(KEY, ENTRY.start, ENTRY.end, BEFORE-timedelta(days=3))
    other = replace(a.links[0], ticker="MOCK", sec_cik="0000005678")
    a = replace(a, links=(a.links[0], other), predictions=a.predictions*2, opening=("A", "B"))
    b = replace(a, event="New idea.", saved_at=ENTRY.saved_at)
    draft = replace(ENTRY, basis="Revenues", usd="117.50")
    lock = replace(draft, ticker=other.ticker, sec_cik=other.sec_cik, usd="106")
    plans = {journal.reference(plan): plan for plan in (a, b)}
    same_time = reconstruct(plans, [draft, lock], draft)
    assert same_time.refs == (journal.reference(a),) and not same_time.other_locks
    assert same_time.nearest == (110, 125)
    prior = replace(lock, saved_at=(BEFORE-timedelta(days=1)).isoformat())
    constrained = reconstruct(plans, [draft, prior], draft)
    assert constrained.nearest == (110,) and constrained.other_locks == (prior,)
    assert not reconstruct({journal.reference(b): b}, [prior], draft)


def test_outcomes_distinguish_impossible_unchanged_and_unknown_before_attributing_improvement():
    assert _score(0, (), 9) == ("No compatible amount", ())
    assert _score(0, (0,), 9) == ("Already fits", ())
    assert _score(0, (7,), None) == ("Needs verified result", ())
    assert _score(0, (-10,), 0) == ("Farther", (-10,))
    assert _score(0, (10,), 5) == ("Same error", (0,))
    assert _score(-2, (0,), 0) == ("Closer", (2,))
    assert _score(0, (-4, 4), 0) == ("Farther", (-4, -4))


def test_same_filing_scores_both_nearest_values_and_withholds_them_when_coverage_changes(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    plan = _plan(KEY, ENTRY.start, ENTRY.end, BEFORE-timedelta(days=2))
    monkeypatch.setattr(journal, "_now", lambda: NOW)
    journal._append(tmp_path, sheet.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(forecasts, "_now", lambda: BEFORE)
    forecasts._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, "Revenues", "117.50",
                    reason="Customer retention")
    monkeypatch.setattr(forecasts, "_now", lambda: NOW)
    saved = forecasts.expectations(tmp_path)
    app = _open(tmp_path, sheet)
    ctx = _context(_prior_year)
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    title = "Forecast consistency and subsequent results"
    detail = "Nearest amounts against the same filing"
    assert not _table(app, title)
    _widget(app.checkbox, "Would a forecast consistent with my explanations have been closer?").check().run()
    assert _table(app, title)[0][2:] == [
        "$117.50", "$110.00 or $125.00", "$130.00", "Depends on tied choice"]
    assert _table(app, detail) == [["$110.00", "$20.00", "−$7.50"], ["$125.00", "$5.00", "+$7.50"]]
    assert _score(Decimal("117.50"), (110, 125), 130)[0] == "Depends on tied choice"
    app.session_state.coverage = {KEY: "Incomplete"}
    app.run()
    assert _table(app, title)[0][-2:] == ["—", "Needs verified result"] and not _table(app, detail)
    assert forecasts.expectations(tmp_path) == saved and not journal.load_tests(tmp_path, sheet, NOW)[1]
