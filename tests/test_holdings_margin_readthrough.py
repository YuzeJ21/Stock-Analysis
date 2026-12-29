"""First and second reports arrive separately. Only live, matched evidence supports a replay."""
from src import holdings_margin_readthrough as flow
from test_holdings_staggered_results import (
    BEFORE, ENTRY, Predictions, _BUTTON, _NOW, _context, _linked_quarters, _open, _pending, _research,
    _shared_filing_setup, _table, _widget, forecasts, journal, portfolio as portfolio,
)


def _sample(make, previous, *, later=False):
    def edit(facts, filings):
        make(facts, filings)
        prior = next(r for r in facts["Revenues"]["units"]["USD"] if r["end"] == "2024-09-30")
        facts["OperatingIncomeLoss"]["units"]["USD"].append(dict(prior, val=previous))
        for row in filings:
            if later and row["reportDate"] == ENTRY.end:
                row.update(acceptanceDateTime="2025-11-03T23:15:00Z")
    return _context(edit)


def test_two_companies_keep_different_starting_margins_and_only_later_disclosures_score(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    second = profile.positions[1].identity
    links = tuple(journal.Link(*k, "Role", "Operating margin falls YoY.", ENTRY.start, ENTRY.end)
                  for k in (second, first))
    predictions = (Predictions("Revenues", "5", "6", "7", "10"), Predictions("Revenues", "9", "10", "11", "12"))
    plan = journal.RangeInvestigation("Input costs.", "Scale.", links, "2026-12-20", "a"*64, BEFORE.isoformat(),
                                      ("First note.", "Second note."), predictions)
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    with monkeypatch.context() as patch:
        patch.setattr(forecasts, "_now", lambda: BEFORE)
        forecasts._save(tmp_path, tuple(p.identity for p in profile.positions), None, second,
                        ENTRY.start, ENTRY.end, "Revenues", "120", review_when="Below", review_usd="120")
    records[first] = _research(first, _sample(_linked_quarters, 12), stamp)
    records[second] = _research(second, _sample(_pending, 8), stamp)
    before = journal.load_tests(tmp_path, profile, _NOW)
    app = _open(tmp_path)
    _widget(app.button, _BUTTON).click().run()
    _widget(app.checkbox, flow.OPEN).check().run()
    assert not app.exception
    rows = _table(app, flow.TITLE)
    assert [r[1:5] for r in rows] == [
        ["8.00%", "$9.60", "No", "Alternative only"], ["6.00%", "$7.20", "Yes", "Original only"]]
    assert "different explanations" in rows[0][-1] and "Only the original" in rows[1][-1]
    assert any("Sales rule quiet at locked sales" in t.value for t in app.text)
    assert not _table(app, flow.REPLAY)
    records[second] = _research(second, _sample(_linked_quarters, 8), stamp)
    app.run()
    assert not app.exception and not _table(app, flow.TITLE)
    assert any(c.value == flow.HOLD for c in app.caption)
    records[second] = _research(second, _sample(_linked_quarters, 8, later=True), stamp)
    app.run()
    assert not app.exception and _table(app, flow.TITLE) == rows
    assert _table(app, flow.REPLAY) == [
        ["Flat YoY", "+$0.80", "+$2.60", "+$3.40", "$3.40"],
        ["Same change", "+$0.60", "+$5.20", "+$5.80", "$5.80"]]
    assert any("Sales rule quiet at reported sales" in t.value for t in app.text)
    assert _widget(app.radio, "My judgment").value is None
    assert journal.load_tests(tmp_path, profile, _NOW) == before
    portfolio[1][second]["filing_comparison_incomplete"] = True
    app.run()
    assert not app.exception and not _table(app, flow.REPLAY) and not _table(app, flow.TITLE)
