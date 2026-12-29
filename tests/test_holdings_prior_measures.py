"""Replay operating evidence at each earlier lock, with later edits kept separate."""
from dataclasses import replace
from datetime import date, datetime

from src import holdings_business_store as store, holdings_expectations as forecast, holdings_prior_measures as replay
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_business_store import READING
from test_holdings_earnings_review import _prior_year
from test_holdings_estimate_accuracy import FUTURE
from test_holdings_expectations import BEFORE, ENTRY, _held, _record
from test_holdings_first_estimates import _open, _text
from test_holdings_fundamentals import KEY, NOW, _context
from test_holdings_profile import _load


def _reading(start, end, day, amount):
    return replace(READING, start=start, end=end, published=day, saved_at=day+"T15:00:00+00:00",
                   amount=amount, excerpt=f"Net deposits were {amount} million.")


OLD = _reading("2024-10-01", "2024-12-31", "2025-02-10", "10")
NEXT = _reading("2025-01-01", "2025-03-31", "2025-05-01", "14")
CORRECTED = _reading("2025-01-01", "2025-03-31", "2025-08-01", "7")
RECENT = _reading("2026-04-01", "2026-06-30", "2026-08-01", "12")
LATEST = _reading("2026-07-01", "2026-09-30", "2026-10-21", "16")


def test_strict_cutoff_basis_and_prior_period_gap():
    def moves(*rows, lock=BEFORE):
        return tuple(replay.movements(rows, KEY, date.fromisoformat(ENTRY.start), date.fromisoformat(ENTRY.end),
                                      lock, NOW))

    m, = moves(OLD, NEXT, CORRECTED)
    assert m.direction == "Up" and m.corrections == (CORRECTED,) and m.lag == "71–106 days"
    assert not moves(OLD, replace(NEXT, saved_at=BEFORE.isoformat()))
    assert not moves(OLD, replace(NEXT, definition="A different definition."))
    assert not moves(OLD, replace(NEXT, start="2025-01-02"))
    assert not moves(OLD, replace(NEXT, sec_cik="0000007777"))
    assert not moves(OLD, NEXT, replace(CORRECTED, published="2025-06-30", saved_at=BEFORE.isoformat()))
    later, = moves(OLD, NEXT, CORRECTED, lock=datetime.fromisoformat("2025-08-02T01:00:00+00:00"))
    assert later.direction == "Down" and not later.corrections


def test_draft_reuses_the_original_movement_then_refuses_to_lock_after_an_operating_correction(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    monkeypatch.setattr(forecast, "_now", lambda: BEFORE)
    _record(tmp_path)
    monkeypatch.setattr(forecast, "_now", lambda: NOW)
    records = [OLD, NEXT, CORRECTED, RECENT, LATEST]
    monkeypatch.setattr(store, "operating_evidence", lambda *a, **kw: ((), tuple(records)))
    ctx = _context(_prior_year)
    saved = _snapshot(ctx)
    monkeypatch.setattr(replay, "list_research_contexts", lambda **kw: [saved])
    app = _open(tmp_path, sheet)
    app.session_state.snapshots = {KEY: saved}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    title = "Operating measures before forecast lock"
    case, = _table(app, title)
    assert case[-5:] == ["71–106 days", "+4 (+40.00%)", "Too low", "+$3.00", "Yes"]
    assert "Later correction" in _text(app) and "Net deposits were 7 million" in _text(app)
    _widget(app.date_input, "Quarter starts").set_value(date.fromisoformat(FUTURE.start))
    _widget(app.date_input, "Quarter ends").set_value(date.fromisoformat(FUTURE.end)).run()
    app.text_input[0].set_value("20")
    _widget(app.button, "Preview before locking").click().run()
    draft = "Comparable moves before earlier forecasts"
    assert _table(app, draft) == [case]
    assert "Earlier estimates · 1 too low" in _text(app)
    records.append(replace(LATEST, amount="8", excerpt="Revised to eight.", saved_at="2026-10-29T14:00:00Z"))
    _widget(app.button, "Save my expectation").click().run()
    assert "Nothing was saved" in _text(app)
    assert forecast.expectations(tmp_path)[0] == (ENTRY,)
    _widget(app.button, "Preview before locking").click().run()
    assert not _table(app, draft)
    records.append(replace(LATEST, amount="17", excerpt="Final version.", saved_at="2026-10-30T12:00:00Z"))
    _widget(app.button, "Preview before locking").click().run()
    assert _table(app, draft) == [case]
    _widget(app.button, "Save my expectation").click().run()
    assert not app.exception and forecast.expectations(tmp_path)[0][-1].end == FUTURE.end
    app.session_state.coverage = {KEY: "Incomplete"}
    app.run()
    assert not _table(app, title)
