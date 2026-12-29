"""Only time-ordered, current sales comparisons may bridge a pending and a reported quarter."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_sales_readthrough import rule_window
from src.holdings_sales_surprises import Sales, scenario
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_staggered_results import _BUTTON, _pending, _setup
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_signed_growth_share_respects_strict_rule_equality_zero_and_nonnegative_sales():
    entry = replace(ENTRY, basis="Revenues", usd="100", review_when="Above", review_usd="110")
    positive = Sales(entry, Decimal(150), Decimal(130))
    negative = replace(positive, reported=Decimal(70))
    assert rule_window(positive, entry, Decimal(100)) == "+50.01% to +100.00%"
    assert rule_window(negative, entry, Decimal(100)) == "-100.00% to -50.01%"
    assert scenario(negative, entry, Decimal(100), Fraction(-1, 2)) == 110
    assert rule_window(positive, replace(entry, review_when="Below", usd="5"), Decimal(100)) == "-25.00% to +100.00%"
    assert rule_window(replace(positive, reported=Decimal(100)), entry, Decimal(100)) == "Never"


def test_first_report_changes_pending_sales_scenarios_then_only_ordered_second_report_scores_them(
        tmp_path, portfolio, monkeypatch):
    profile, first, second, records, filed, stamp = _setup(tmp_path, portfolio, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(forecasts, "_now", lambda: BEFORE)
        forecasts._save(tmp_path, tuple(p.identity for p in profile.positions), forecasts.expectations(tmp_path)[1],
                        first, ENTRY.start, ENTRY.end, "Revenues", "120")
    initial = forecasts.expectations(tmp_path)
    app = _open(tmp_path)
    _widget(app.button, _BUTTON).click().run()
    _widget(app.checkbox, "What would the first sales surprise mean for another holding?").check().run()
    title = "Sales scenarios for MOCK after FICT"
    rows = _table(app, title)
    assert [r[1] for r in rows] == ["USD 100.00", "USD 110.00", "USD 115.00", "USD 120.00"]
    assert all(r[-1] == "Pending" for r in rows)
    _widget(app.number_input, "Share of the first growth surprise to test (%)").set_value(-25.).run()
    assert _table(app, title)[1][1:3] == ["USD 107.50", "In"]
    records[second] = filed
    app.run()
    assert not _table(app, title) and any("distinct first filing" in c.value for c in app.caption)

    def later(facts, filings):
        _linked_quarters(facts, filings)
        next(r for r in filings if r["reportDate"] == ENTRY.end)["acceptanceDateTime"] = "2025-11-03T22:12:00Z"

    records[second] = _research(second, _context(later), stamp)
    app.run()
    assert [r[-1] for r in _table(app, title)] == ["Farther", "Reference", "Closer", "Closer"]
    portfolio[1][second]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, title)
    assert forecasts.expectations(tmp_path) == initial and _NOW.isoformat() == stamp


def test_daily_sales_question_rechecks_changed_click_and_reopens_once_the_second_stock_files(
        tmp_path, portfolio, monkeypatch):
    from test_holdings_daily import _daily
    from test_holdings_daily_session import _questions, _select

    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    ids = tuple(p.identity for p in profile.positions)
    second = ids[1]
    with monkeypatch.context() as m:
        m.setattr(forecasts, "_now", lambda: BEFORE)
        m.setattr(journal, "_now", lambda: BEFORE)
        for key in ids[:2]:
            forecasts._save(tmp_path, ids, forecasts.expectations(tmp_path)[1], key, ENTRY.start, ENTRY.end,
                            "Revenues", "120", reason="Private business event")
        links = tuple(journal.Link(*key, "Owner role", "Revenue rises YoY.", ENTRY.start, ENTRY.end)
                      for key in ids[:2])
        journal.save_plan(tmp_path, profile.revision, None, "Private cycle", "Review the result", links, "2027-01-15")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    records[second] = _research(second, _context(_pending), stamp)
    app = _open(tmp_path)
    assert "First result available" in _daily(app) and "Private" not in _daily(app)
    app.button(key="hp-reading-start").click().run()
    _select(app, "What could the FICT sales surprise mean for MOCK?")
    _widget(app.button, "Read and continue").click().run()
    assert any("Read ·" in x and "sales surprise" in x for x in _questions(app).options)
    other = _open(tmp_path)

    def later(facts, filings):
        _linked_quarters(facts, filings)
        next(r for r in filings if r["reportDate"] == ENTRY.end)["acceptanceDateTime"] = "2025-11-03T22:12:00Z"

    records[second] = _research(second, _context(later), stamp)
    _widget(other.button, "Test MOCK sales after FICT · 2025-09-30").click().run()
    assert any("linked sales comparison changed" in w.value for w in other.warning)
    assert not _table(other, "Sales scenarios for MOCK after FICT")
    app.run()
    phrase = "Did the FICT surprise carry through to MOCK?"
    assert any("Changed ·" in x and phrase in x for x in _questions(app).options)
    _select(app, phrase)
    _widget(app.button, "Compare linked sales").click().run()
    assert _table(app, "Sales scenarios for MOCK after FICT")[-1][-1] == "Closer"
    assert not journal.load_tests(tmp_path, profile, _NOW)[1]
