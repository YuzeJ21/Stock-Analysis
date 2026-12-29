"""One checked quarterly filing, the other still pending. No real company data."""
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_staggered_results import bands
from test_holdings_business_review import _table, _widget
from test_holdings_daily import _daily
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_adjacent_prediction_ranges_do_not_share_an_interior_and_partition_each_result_once():
    touching = Predictions("Revenues", "0", "110", "110", "120")
    rows = bands(touching, sales=True)
    assert [r.label() for r in rows] == ["[0 to 110)", "Exactly 110", "(110 to 120]", "Above 120"]
    assert rows[1].fit == "Both" and [r.touches(110, 110) for r in rows] == [False, True, False, False]
    for pair in (Predictions("NetIncomeLoss", "-1", "2", "0", "1"),
                 Predictions("NetIncomeLoss", "0", "2", "-1", "0.01"),
                 Predictions("NetIncomeLoss", "1.01", "2", "-1", "1")):
        rows = bands(pair, sales=False)
        for value in map(Decimal, ("-3", "-1", "-0.5", "0", "0.01", "1", "1.005", "1.01", "1.5", "2", "3")):
            assert [band.fit for band in rows if band.touches(value, value)] == [pair.fit(value, value)]
    assert not any(r.fit == "Both" for r in rows)
    assert pair.fit(0, 2) == "Both"


def _pending(facts, filings):
    _linked_quarters(facts, filings)
    filings[:] = [f for f in filings if f["reportDate"] < ENTRY.end]
    for field in facts.values():
        for rows in field.get("units", {}).values():
            rows[:] = [row for row in rows if row["accn"] != "0000001234-25-000003"]


def _setup(tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    second = profile.positions[1].identity
    links = tuple(journal.Link(*k, "Private role", "Revenue falls YoY.", ENTRY.start, ENTRY.end)
                  for k in (second, first))
    predictions = (Predictions("Revenues", "100", "110", "110", "140"),
                   Predictions("Revenues", "125", "140", "100", "110"))
    plan = journal.RangeInvestigation("Volume expanded.", "Shipments moved forward.", links, "2026-12-20",
                                      "a"*64, BEFORE.isoformat(), ("Private note.", "Earlier reading."), predictions)
    monkeypatch.setattr(journal, "_now", lambda: BEFORE)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    with monkeypatch.context() as patch:
        patch.setattr(forecasts, "_now", lambda: BEFORE)
        forecasts._save(tmp_path, tuple(p.identity for p in profile.positions), None, second,
                        ENTRY.start, ENTRY.end, "Revenues", "110", low_usd="106", high_usd="120")
    filed = records[second]
    records[second] = _research(second, _context(_pending), stamp)
    return profile, first, second, records, filed, stamp


_BUTTON = "After FICT · Test MOCK outcomes · 2025-09-30"


def test_before_review_date_an_owner_can_explore_exact_second_result_then_only_the_real_filing_closes_it(
        tmp_path, portfolio, monkeypatch):
    profile, first, second, records, filed, stamp = _setup(tmp_path, portfolio, monkeypatch)
    before = journal.load_tests(tmp_path, profile, _NOW)
    app = _open(tmp_path)
    assert "First paired result ready" in _daily(app) and "Private note" not in _daily(app)
    _widget(app.button, _BUTTON).click().run()
    rows = _table(app, "Possible paired outcomes")
    assert [r[-1] for r in rows] == ["Outside", "Range only", "Point and range", "Range only", "Outside"]
    assert rows[2][0] == "Exactly 110" and rows[2][2].startswith("Only the original")
    assert "different explanations" in rows[3][2]
    assert any("Accepted 2025-11-03" in t.value for t in app.text)
    assert not any(w.label == "Challenge these predictions together" for w in app.checkbox)
    _widget(app.text_input, "Try a hypothetical MOCK result").input("110.001").run()
    assert any("Hypothetical only" in t.value and "Alternative only" in t.value for t in app.text)
    assert _widget(app.radio, "My judgment").value is None
    records[second] = filed
    app.run()
    assert not app.exception and not any("Hypothetical only" in t.value for t in app.text)
    assert any("Across both companies" in t.value and "Neither fits both" in t.value for t in app.text)
    assert journal.load_tests(tmp_path, profile, _NOW) == before
    fresh = _open(tmp_path)
    assert _BUTTON not in [w.label for w in fresh.button]


def test_changed_first_filing_rejects_stale_navigation_and_incomplete_second_inventory_has_no_prompt(
        tmp_path, portfolio, monkeypatch):
    profile, first, second, records, filed, stamp = _setup(tmp_path, portfolio, monkeypatch)
    app = _open(tmp_path)

    def correction(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 131

    records[first] = _research(first, _context(correction), stamp)
    _widget(app.button, _BUTTON).click().run()
    assert not app.exception and any("paired filing evidence changed" in w.value for w in app.warning)
    assert not any(w.label.startswith("Try a hypothetical") for w in app.text_input)
    portfolio[1][second]["filing_comparison_incomplete"] = True
    fresh = _open(tmp_path)
    assert not fresh.exception and _BUTTON not in [w.label for w in fresh.button]
