"""Check unflagged thesis warnings on synthetic forecasts before publication."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_thesis_preview as preview
from src.research_thesis_journal import append_journal_entry
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_explanation_search import _filed_condition
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _research, _shared_filing_setup
from test_online_filing_context import _filing


def test_coincident_boundary_is_silent_and_the_opposite_direction_can_fire_outside_the_warning():
    test = preview.WarningTest("", None, Decimal("-5"), True, "", "", "", "")
    draft = replace(ENTRY, usd="-5", low_usd="-10", high_usd="0", review_when="Below", review_usd="-5")
    assert [(item.label(), item.fit) for item in preview.ranges(draft, test)] == [
        ("[-10 to -5)", ("No warning", "Flagged")),
        ("Exactly -5", ("No warning", "Quiet")),
        ("(-5 to 0]", ("Warning", "Quiet"))]
    exact = replace(draft, low_usd="", high_usd="", review_when="", review_usd="")
    point, = preview.ranges(exact, test)
    assert point.fit == ("No warning", "No rule") and point.label() == "Exactly -5"


def test_forecast_preview_exposes_the_silent_interval_and_holds_a_changed_condition_or_filing(
        tmp_path, portfolio, monkeypatch):
    profile, _, key, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    path, old = _filed_condition(tmp_path, "Revisit if revenue falls YoY.", "2026-06-17T12:00:00Z")

    def baseline(revenue):
        def add(facts, filings):
            accession = "0000001234-26-000038"
            filings.append(_filing("2026-03-31", "2026-05-01", accession, "10-Q"))
            for concept in ("Revenues", "OperatingIncomeLoss", "NetIncomeLoss"):
                rows = facts[concept]["units"]["USD"]
                rows.append(dict(rows[0], start="2026-01-01", end="2026-03-31", filed="2026-05-01",
                                 accn=accession, fy=2026, val=revenue if concept == "Revenues" else 10))
        return _research(key, _context(add), stamp)

    records[key] = baseline(100)
    snapshots = [records[key][0]]
    monkeypatch.setattr(preview, "list_research_contexts", lambda **kw: snapshots)
    app = _open(tmp_path)
    _section(app, "Financials")

    def run(label=None):
        if label:
            _widget(app.button, label).click()
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    _widget(app.text_input, "My expectation in full USD").input("95")
    _widget(app.text_input, "Lowest expected USD").input("80")
    _widget(app.text_input, "Highest expected USD").input("120")
    _widget(app.selectbox, "Revisit if reported amount is").select("Below")
    _widget(app.text_input, "Review threshold in full USD").input("90")
    inspect, lock = "Preview before locking", "Save my expectation"
    title = "Would my draft miss a thesis warning?"
    run(inspect)
    assert _table(app, title) == [["[80 to 90)", "Warning", "Flagged", "—"],
                                  ["[90 to 100)", "Warning", "Quiet", "Yes"],
                                  ["[100 to 120]", "No warning", "Quiet", "—"]]
    assert not forecasts.expectations(tmp_path)[0]
    later = "2026-06-18T12:00:00Z"
    append_journal_entry(path, replace(old, entry_id="later", summary="Revenue rises YoY.",
                                       recorded_at=later, effective_at=later))
    before = path.read_bytes()
    run(lock)
    assert not forecasts.expectations(tmp_path)[0] and any("Preview" in w.value for w in app.warning)
    run(inspect)
    assert _table(app, title)[-1][:3] == ["(100 to 120]", "Warning", "Quiet"]
    snapshots.append(baseline(101)[0])
    run(lock)
    assert not forecasts.expectations(tmp_path)[0] and any("Preview" in w.value for w in app.warning)
    snapshots.pop()
    run(inspect)
    run(lock)
    row, = forecasts.expectations(tmp_path)[0]
    assert row.usd == "95" and row.review_usd == "90" and not row.thesis_ref
    assert path.read_bytes() == before
