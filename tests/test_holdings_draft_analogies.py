"""Matched forecast language across fictional issuers and rechecks under the forecast lock."""
from dataclasses import replace
from datetime import date

from src import holdings_draft_analogies as analogies, holdings_expectations as forecasts
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import KEY, OTHER, _context
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_retrieve_before_scoring_without_leaking_shared_or_unchanged_terms_across_sides():
    other = OTHER.ticker, OTHER.sec_cik
    draft = replace(ENTRY, start="2027-01-01", end="2027-03-31", saved_at=_NOW.isoformat(),
                    reason="Cloud demand limits account growth.", alternative="Account signups follow new promotions.")
    earlier = replace(ENTRY, ticker=other[0], sec_cik=other[1], reason="New promotions lift sales.",
                      alternative="Cloud demand weakened.")
    shared = replace(earlier, reason="Cloud demand", alternative="Demand for cloud services")
    during = replace(earlier, saved_at="2025-07-01T12:00:00Z")
    owner = replace(ENTRY, reason=earlier.reason, alternative=earlier.alternative)
    stale = replace(earlier, ticker="GONE")
    held = {KEY, other}
    assert not list(analogies.retrieve((shared, during, owner, stale), draft, held))
    results = list(analogies.retrieve((earlier,), draft, held))
    assert [(m.side, m.earlier_side, m.words) for m in results] == [
        ("Original", "Alternative", ("cloud", "demand")), ("Alternative", "Original", ("new", "promotions"))]


def test_preview_uses_another_companys_words_but_never_transfers_its_estimate(tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    ids = tuple(p.identity for p in profile.positions)
    peer = ids[1]
    monkeypatch.setattr(forecasts, "_now", lambda: BEFORE)
    forecasts._save(tmp_path, ids, None, peer, ENTRY.start, ENTRY.end, "Revenues", "105",
                    reason="Price increases.", alternative="Delayed cloud orders.", review_when="Above", review_usd="130")
    initial = forecasts.expectations(tmp_path)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    saved = [records[peer][0]]
    monkeypatch.setattr(analogies, "list_research_contexts", lambda **kw: saved)
    app = _open(tmp_path)
    _section(app, "Financials")

    def run(action=None):
        if action:
            _widget(app.button, action).click()
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    _widget(app.text_input, "My expectation in full USD").input("175")
    reason = "What has to be true for this estimate? (optional)"
    _widget(app.text_input, reason).input("Deferred cloud orders.")
    _widget(app.checkbox, "Find similar reasoning at other holdings before I lock").check()
    run("Preview before locking")
    assert _table(app, "Where I used similar reasoning at other holdings") == [
        ["Original", "cloud, orders", peer[0], ENTRY.end, "Alternative", "Estimate low", "Quiet"]]
    assert forecasts.expectations(tmp_path) == initial
    _widget(app.text_input, reason).input("Cloud orders disappeared.")
    run("Save my expectation")
    assert forecasts.expectations(tmp_path) == initial and any("Preview" in w.value for w in app.warning)
    run("Preview before locking")

    def revised(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 120

    saved.append(_research(peer, _context(revised), stamp)[0])
    run("Save my expectation")
    assert forecasts.expectations(tmp_path) == initial and any("Preview" in w.value for w in app.warning)
    saved.pop()
    run("Preview before locking")
    run("Save my expectation")
    entry = forecasts.expectations(tmp_path)[0][-1]
    assert (entry.ticker, entry.usd, entry.reason) == (first[0], "175", "Cloud orders disappeared.")
