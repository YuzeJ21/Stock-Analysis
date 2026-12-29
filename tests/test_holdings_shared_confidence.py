"""Personal miss probabilities before and after two synthetic reports."""
from dataclasses import replace
from datetime import datetime, timezone
from fractions import Fraction

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_shared_confidence import _pct, bounds, valid_group
from test_holdings_business_review import _table, _widget
from test_holdings_open_forecasts import _open_quarter
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_bounds_allow_perfect_dependence_disjoint_misses_and_guaranteed_outcomes():
    assert bounds([20, 40]) == [(1, 80, 100), (2, 40, 60)]
    assert bounds([90, 90]) == [(1, 10, 20), (2, 0, 10)]
    assert bounds([100, 0, 0]) == [(1, 100, 100), (2, 100, 100), (3, 0, 0)]
    assert bounds([10, 90, 95])[1] == (2, Fraction(5, 2), 15)
    assert bounds([30]*3)[1] == (2, 55, 100)
    assert bounds([60]*3)[1] == (2, 10, 60)
    assert (_pct(Fraction(100, 3), False), _pct(Fraction(100, 3), True)) == ("33.33%", "33.34%")


def _shared(tmp_path, portfolio, monkeypatch, *, future=False, due="2025-11-06"):
    if future:
        profile, _, ids = _open_quarter(tmp_path, portfolio, monkeypatch)
        period = "2027-01-01", "2027-03-31"
        clock = _NOW
    else:
        profile, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
        ids = tuple(p.identity for p in profile.positions)
        period = "2025-07-01", "2025-09-30"
        clock = datetime(2025, 6, 29, tzinfo=timezone.utc)
    monkeypatch.setattr(journal, "_now", lambda: clock)
    monkeypatch.setattr(forecasts, "_now", lambda: clock)
    links = tuple(journal.Link(*key, "Supplier", "Revenue rises YoY.", *period) for key in ids[:2])
    plan = journal.save_plan(tmp_path, profile.revision, None, "Demand", "Check both orders", links,
                             "2027-05-30" if future else due)
    for key, limit, chance in zip(ids[:2], ("130", "110"), ("90", "80"), strict=True):
        forecasts._save(tmp_path, ids, forecasts.expectations(tmp_path)[1], key, *period, "Revenues", "105",
                        low_usd="95", high_usd=limit, review_when="Above", review_usd="130",
                        range_confidence=chance, reason="Customer renewals accelerated.",
                        alternative="Timing temporarily increased orders.")
    clock = _NOW
    return plan, ids


_LABEL = "Could several of my forecast ranges miss together?"
_TITLE = "Chance of simultaneous range misses"
_ROWS = [["1", "20.00%", "30.00%"], ["2", "0.00%", "10.00%"]]


def test_daily_quantifies_locked_overlap_and_holds_back_missing_or_late_inputs(tmp_path, portfolio, monkeypatch):
    plan, ids = _shared(tmp_path, portfolio, monkeypatch, future=True)
    entries, _ = forecasts.expectations(tmp_path)
    assert valid_group(plan, entries) and not valid_group(plan, entries[::-1])
    later = replace(entries[1], start="2027-03-01", end="2027-05-31", saved_at="2027-03-31T00:00:00+00:00")
    extended = replace(plan, links=(plan.links[0], replace(plan.links[1], start=later.start, end=later.end)),
                       review_by="2027-06-30")
    assert not valid_group(extended, (entries[0], later))
    app = _open(tmp_path)
    _widget(app.checkbox, "Could my forecast rules miss a shared risk?").check().run()
    _widget(app.checkbox, _LABEL).check().run()
    assert _table(app, _TITLE) == _ROWS
    assert any("0.30 across 2 companies" in t.value for t in app.text)
    portfolio[1][ids[0]]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, _TITLE)


def test_replay_distinguishes_range_misses_from_dollar_rules_and_includes_endpoint(tmp_path, portfolio, monkeypatch):
    _, ids = _shared(tmp_path, portfolio, monkeypatch)
    before = forecasts.expectations(tmp_path)
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-06 ET").click().run()
    _widget(app.checkbox, "Which forecast rules caught the filed results?").check().run()
    _widget(app.checkbox, _LABEL).check().run()
    assert _table(app, _TITLE) == [[*_ROWS[0], "Yes"], [*_ROWS[1], "No"]]
    assert [r[-2:] for r in _table(app, "My linked range commitments")] == [
        ["Within my range", "Quiet"], ["USD 20 above my range", "Quiet"]]
    portfolio[1][ids[1]]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, _TITLE) and forecasts.expectations(tmp_path) == before
