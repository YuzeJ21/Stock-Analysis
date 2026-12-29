"""One issuer's original direction and pre-lock baseline govern its review threshold."""
from dataclasses import replace
from datetime import datetime

from src import holdings_expectations as forecasts
from src.holdings_pair_forecasts import comparisons
from test_holdings_business_review import _table
from test_holdings_candidate_history import FICT, _record, _history, KEY
from test_holdings_daily_notes import _seed, _SAVED, _TITLE
from test_holdings_daily_session import _button
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_online_filing_context import _filing


def _later(facts, filings):
    _history(facts, filings)
    accession = "0000001234-26-000038"
    filings.append(_filing("2026-03-31", "2026-05-01", accession, "10-Q"))
    for concept in ("Revenues", "OperatingIncomeLoss", "NetIncomeLoss"):
        rows = facts[concept]["units"]["USD"]
        rows.append(dict(rows[0], start="2026-01-01", end="2026-03-31", filed="2026-05-01",
                         accn=accession, fy=2026, val=110 if concept == "Revenues" else 10))


def _entry():
    return forecasts.Expectation(*KEY, "2026-01-01", "2026-03-31", "Revenues", "105", "2026-01-02T01:00:00+00:00",
                                 low_usd="90", high_usd="130", review_when="Above", review_usd="110")


def test_forecast_requires_prior_publication_exact_measure_and_matching_issuer(tmp_path, portfolio, monkeypatch):
    _, group, _, _, note = _seed(tmp_path, portfolio, monkeypatch)
    record = replace(_record(_later), coverage="Checked")
    entry = _entry()
    watch = {KEY: (FICT, None, lambda: record)}
    rejected = (replace(entry, saved_at="2025-11-03T22:11:00+00:00"), replace(entry, basis="SalesRevenueNet"),
                replace(entry, ticker="MOCK"), replace(entry, sec_cik="0000006789"))
    case, = comparisons(group.links[0], note, watch, [*rejected, entry], _NOW)
    assert case.entry == entry and case.test.before == 100 and case.result.figures["Revenues"] == 110
    assert case.quiet == ("(100 to 110]",)
    assert case.outcome(100) == "No warning · Quiet" and case.outcome(111) == "Warning · Flagged"
    assert not list(comparisons(group.links[1], note, watch, [entry], _NOW))
    record = replace(_record(_history), coverage="Checked")
    pending, = comparisons(group.links[0], note, watch, [entry], _NOW)
    assert not pending.result and pending.quiet == case.quiet


def test_original_pair_note_traces_actual_warning_even_at_quiet_threshold(tmp_path, portfolio, monkeypatch):
    profile, _, key, records, note = _seed(tmp_path, portfolio, monkeypatch)
    record = _record(_later)
    records[key] = record.saves[0], record.inventory
    entry = _entry()
    monkeypatch.setattr(forecasts, "_now", lambda: datetime.fromisoformat(entry.saved_at))
    ids = tuple(p.identity for p in profile.positions)
    forecasts._save(tmp_path, ids, None, key, entry.start, entry.end, entry.basis, entry.usd,
                    low_usd=entry.low_usd, high_usd=entry.high_usd, review_when=entry.review_when,
                    review_usd=entry.review_usd)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    app = _open(tmp_path)
    _button(app, _TITLE+_SAVED).click().run()
    assert not app.exception and any(note.interpretation in t.value for t in app.text)
    row, = _table(app, "Did my later estimates cover the original warning?")
    assert row[-2:] == ["(100 to 110]", "Warning missed by rule"]
    assert _table(app, "Where could my rule miss the pair warning?")[1] == [
        "(100 to 110]", "Warning", "Quiet", "Yes", "Yes"]
    assert forecasts.expectations(tmp_path)[0] == (entry,)
