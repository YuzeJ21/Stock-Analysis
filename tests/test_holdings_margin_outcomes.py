"""Operating profit scenarios from independent sales and margin inputs with checked filings."""
from dataclasses import replace
from datetime import timedelta
from fractions import Fraction

from src import holdings_margin_outcomes as profit
from test_holdings_watchlist_fit import _context, _linked_quarters, _research
from test_holdings_prediction_alignment import (
    BEFORE, ENTRY, Predictions, _NOW, _open, _plan, _shared_filing_setup, _table, _widget,
    first, forecasts, journal, portfolio as portfolio,
)


def _margin(key):
    base = _plan(key, ENTRY.start, ENTRY.end, BEFORE)
    link = replace(base.links[0], test="Operating margin falls YoY.")
    return replace(base, links=(link,), predictions=(Predictions("Revenues", "7", "9", "9", "11"),),
                   review_by="2025-11-05")


def test_losses_mixed_signs_and_exact_subcent_gaps():
    assert profit.limits((50, 100), (-20, -10)) == (-20, -5)
    assert profit.limits((50, 100), (-20, 10)) == (-20, 10)
    expected, sales, margin, total = profit.effects(1, 2, 0, ("-0.02", "-0.01"))
    assert expected == sales == -Fraction(3, 20000)
    assert sales+margin == total == -expected
    key = ENTRY.ticker, ENTRY.sec_cik
    plan = _margin(key)
    link, pair = plan.links[0], plan.predictions[0]
    entry = replace(ENTRY, basis="Revenues", usd="20")
    assert profit.matching(link, pair, (entry,), _NOW) == entry
    for records in ((ENTRY,), (entry, entry), (replace(entry, usd="0"),), (replace(entry, basis="SalesRevenueNet"),),
                    (replace(entry, start="2025-07-02"),), (replace(entry, ticker="MOCK"),)):
        assert not profit.matching(link, pair, records, _NOW)
    assert not profit.matching(link, pair, (entry,), BEFORE-timedelta(days=1))


def test_business_review_separates_sales_and_margin_then_withholds_only_disputed_outcome(
        tmp_path, portfolio, monkeypatch):
    profile, _, key, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")

    def comparable(facts, filings):
        _linked_quarters(facts, filings)
        prior = next(r for r in facts["Revenues"]["units"]["USD"] if r["end"] == "2024-09-30")
        operating = facts["OperatingIncomeLoss"]["units"]["USD"]
        operating.append(dict(prior, val=11))
        for row in operating:
            if row["end"] == "2025-09-30":
                row.update(val=12.35)

    records[key] = _research(key, _context(comparable), stamp)
    plan = _margin(key)
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(forecasts, "_now", lambda: BEFORE-timedelta(days=1))
    first._save(tmp_path, profile.revision, None, None, key, ENTRY.start, ENTRY.end, "Revenues", "100", "")
    monkeypatch.setattr(forecasts, "_now", lambda: BEFORE+timedelta(days=1))
    forecasts._save(tmp_path, tuple(p.identity for p in profile.positions), None, key, ENTRY.start, ENTRY.end,
                    "Revenues", "120", low_usd="110", high_usd="130")
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-05 ET").click().run()
    _widget(app.checkbox, "Which explanation did my forecasts fit?").check().run()
    assert not app.exception
    assert [r[-2:] for r in _table(app, profit.TITLE)] == [
        ["$7.00 to $9.00", "$9.00 to $11.00"],
        ["$8.40 to $10.80", "$10.80 to $13.20"],
        ["$7.70 to $11.70", "$9.90 to $14.30"],
        ["$9.10 to $11.70", "$11.70 to $14.30"]]
    assert _table(app, profit.BRIDGE) == [
        ["FICT", "Original", "$9.60", "+$0.80", "+$1.95", "+$2.75"],
        ["FICT", "Alternative", "$12.00", "+$1.00", "−$0.65", "+$0.35"]]
    assert _table(app, "Competing explanations")[0][-1] == "Alternative only"
    assert any("First estimate" in t.value and "Retrospective" in t.value for t in app.text)
    assert _widget(app.radio, "My judgment").value is None
    portfolio[1][key]["filing_comparison_incomplete"] = True
    app.run()
    assert not app.exception and len(_table(app, profit.TITLE)) == 3
    assert not _table(app, profit.BRIDGE)
    assert not any("Verify operating profit" in b.proto.label for b in app.get("link_button"))
