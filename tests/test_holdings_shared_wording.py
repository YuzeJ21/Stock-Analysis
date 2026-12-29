"""Discover an unlinked forecast pair, confirm both roles and reopen the owner's portfolio test."""
from dataclasses import replace
from datetime import date, timedelta

import pytest

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_open_forecasts import _match
from src.holdings_shared_wording import pairs
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_distinct_side_words_require_different_issuers_and_overlapping_windows():
    a = replace(ENTRY, reason="Cloud orders grew.", alternative="Cloud revenue slipped.")
    b = replace(a, ticker="TEST", sec_cik="0000000512", alternative="Other sales.")
    assert not list(pairs((a, b)))
    c = replace(a, reason="Cloud orders grew.", alternative="Other sales.")
    pair, = pairs((c, b))
    assert pair.overlaps == (("Original", "Original", ("cloud", "orders")),
                             ("Alternative", "Alternative", ("other", "sales")))
    assert not list(pairs((c, replace(b, sec_cik=c.sec_cik))))
    assert not list(pairs((c, replace(b, start="2025-10-01", end="2025-12-31"))))


def test_different_revenue_definitions_leave_pair_uncovered_and_out_of_forecast_exposure():
    a = replace(ENTRY, basis="SalesRevenueNet", reason="Cloud orders")
    b = replace(a, ticker="TEST", sec_cik="0000000512", basis="Revenues")
    pair, = pairs((a, b))
    links = tuple(journal.Link(e.ticker, e.sec_cik, "Volume", "Revenue falls YoY.", e.start, e.end)
                  for e in (b, a))
    band = journal.Predictions("Revenues", "50", "75", "80", "100")
    plan = journal.RangeInvestigation("Volume", "Mix", links, "2025-11-05", "a"*64, BEFORE.isoformat(),
                                      ("Earlier reading", "Other reading"), (band, band))
    assert not pair.covered(links, plan=plan)
    assert _match(plan, links[1], (a, b), {"now": _NOW}, include_closed=True) == (
        None, "Prediction uses a different sales definition")
    assert pair.covered(links, plan=replace(plan, predictions=(band, replace(band, basis=a.basis))))


def test_daily_to_saved_business_test_uses_exact_locked_metrics_and_rejects_changed_dates(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    ids = tuple(p.identity for p in profile.positions)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW-timedelta(days=1))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    forecasts._save(tmp_path, ids, None, first, "2027-01-01", "2027-03-31", "Revenues", "110",
                    reason="Chip capacity expansion.", alternative="Price change.")
    forecasts._save(tmp_path, ids, forecasts.expectations(tmp_path)[1], ids[1], "2027-02-01", "2027-04-30",
                    "NetIncomeLoss", "15", reason="Better pricing.", alternative="Chip capacity falls.")
    initial = forecasts.expectations(tmp_path)
    pair, = pairs(initial[0])
    links = tuple(journal.Link(e.ticker, e.sec_cik, "Seller", test, "2027-01-01", "2027-03-31")
                  for e, test in zip(pair.entries, ("Revenue falls YoY.", "Net income rises YoY."), strict=True))
    with pytest.raises(ValueError):
        journal.save_plan(tmp_path, profile.revision, None, "Demand", "Orders?", links, "2027-05-10", pair=pair)
    app = _open(tmp_path)
    assert not any("Chip capacity" in t.value for t in app.text)
    _widget(app.checkbox, "Do my open forecasts rely on the same assumption?").check().run()
    assert any("FICT original · MOCK alternative" in t.value for t in app.text)
    _widget(app.checkbox, "Plan a shared test for these forecasts").check().run()
    assert all(c.startswith("Net income ") for c in _widget(app.selectbox, "What would challenge the MOCK link?").options)
    _widget(app.text_input, "Shared business event").input("Capacity pressure")
    _widget(app.text_input, "What would you want to know after results?").input("Were margins protected?")
    for name, role, test in (("FICT", "Buyer", "Revenue falls YoY."), ("MOCK", "Supplier", "Net income rises YoY.")):
        _widget(app.text_input, f"How does the event affect {name}?").input(role)
        _widget(app.selectbox, f"What would challenge the {name} link?").select(test)
    app.run()
    _widget(app.date_input, "Review the group on (ET)").set_value(date(2027, 5, 10)).run()
    assert _widget(app.button, "Save portfolio test").disabled and not journal.load_tests(tmp_path, profile, _NOW)[0]
    _widget(app.checkbox, "I checked each role, test and quarter").check().run()
    _widget(app.button, "Save portfolio test").click().run()
    assert not app.exception
    plans, reviews, _ = journal.load_tests(tmp_path, profile, _NOW)
    assert len(plans) == 1 and not reviews and pair.covered(next(iter(plans.values())).links)
    assert forecasts.expectations(tmp_path) == initial
    next(b for b in app.button if b.label.startswith("Open shared test")).click().run()
    assert [r[3:5] for r in _table(app, "Portfolio thesis tests")] == [
        ["2027-01-01", "2027-03-31"], ["2027-02-01", "2027-04-30"]]
