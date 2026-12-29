"""Open portfolio tests and immutable forecasts on four fictional issuers."""
from dataclasses import replace
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_open_forecasts import _example
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _research, _shared_filing_setup
from test_online_filing_context import _filing


def test_all_unflagged_endpoints_respect_strict_rules_even_with_losses_and_zero():
    row = replace(ENTRY, usd="0", low_usd="-7", high_usd="4", review_when="Above", review_usd="0")
    assert _example(row, Decimal(-1), True) == ("Rule can miss", 0)
    assert _example(row, Decimal(0), True) == ("Rule catches test", None)
    assert _example(row, Decimal(-7), False) == ("Outside range", None)
    point = replace(row, low_usd="", high_usd="", review_when="", review_usd="")
    assert _example(point, Decimal(0), False) == ("Point outside", None)
    assert _example(point, Decimal(1), False) == ("No review rule", 0)


def _open_quarter(tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    ids = tuple(p.identity for p in profile.positions)

    def baseline(facts, filings):
        accession = "0000001234-26-000038"
        filings.append(_filing("2026-03-31", "2026-05-01", accession, "10-Q"))
        for concept in ("Revenues", "OperatingIncomeLoss", "NetIncomeLoss"):
            rows = facts[concept]["units"]["USD"]
            rows.append(dict(rows[0], start="2026-01-01", end="2026-03-31", filed="2026-05-01",
                             accn=accession, fy=2026, val=100 if concept == "Revenues" else 10))

    for key in ids:
        portfolio[1][key].update(last_split=None, filing_success_at=stamp)
        records[key] = _research(key, _context(baseline), stamp)
    return profile, first, ids


def test_daily_rechecks_shared_risk_coverage_and_opens_the_exact_original_event(tmp_path, portfolio, monkeypatch):
    profile, first, ids = _open_quarter(tmp_path, portfolio, monkeypatch)
    tests = ("Revenue falls YoY.", "Revenue rises YoY.", "Net income falls YoY.", "Operating margin falls YoY.")
    period = "2027-01-01", "2027-03-31"
    links = tuple(journal.Link(*key, "Exposure to demand", test, *period) for key, test in zip(ids, tests, strict=True))
    plan = journal.save_plan(tmp_path, profile.revision, None, "Private supply question", "Who would miss?", links,
                             "2027-05-30")
    for key, condition, limit in ((first, "Below", "90"), (ids[1], "Above", "100")):
        forecasts._save(tmp_path, ids, forecasts.expectations(tmp_path)[1], key, *period, "Revenues", "95",
                        low_usd="80", high_usd="110", review_when=condition, review_usd=limit,
                        reason="Private expectation.")
    original = forecasts.expectations(tmp_path)
    app = _open(tmp_path)
    title = "Shared risks before quarter end"
    assert not _table(app, title) and not any("Private expectation" in t.value for t in app.text)
    _widget(app.checkbox, "Could my forecast rules miss a shared risk?").check().run()
    rows = _table(app, title)
    assert [r[-2] for r in rows] == ["Rule can miss", "Rule catches test", "No matching lock", "No matching margin rule"]
    assert rows[0][-1] == "$90.00" and any("FICT · 8.58%" in t.value for t in app.text)
    assert any("10-Q ended 2026-03-31" in b.proto.label for b in app.get("link_button"))
    portfolio[1][first]["filing_comparison_incomplete"] = True
    portfolio[1][ids[1]]["price_status"] = "stale"
    app.run()
    assert _table(app, title)[0][-1] == "—" and _table(app, title)[1][-2] == "Rule catches test"
    assert not any("FICT · 8.58%" in t.value for t in app.text)
    _widget(app.button, "Open this portfolio test").click().run()
    assert not app.exception and _widget(app.selectbox, "Portfolio test").value == journal.reference(plan)
    assert forecasts.expectations(tmp_path) == original and journal.load_tests(tmp_path, profile, _NOW)[1] == {}
