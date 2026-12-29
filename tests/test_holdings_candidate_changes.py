"""Distinguish a change in relative results from a change in what the owner asks for."""
from dataclasses import replace
from datetime import datetime

from src import holdings_candidate_criteria as store, holdings_research_priority as memory
from src.holdings_candidate_changes import compare
from src.holdings_profile import save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _open_shortlist, _research, _shared_filing_setup


def _priority(candidate, holding):
    def earlier(key, value):
        folder = f"https://www.sec.gov/Archives/edgar/data/{int(key[1])}/{key[1]}"
        return memory.Basis(*key, "10-Q", "2025-04-01", "2025-06-30", "2024-04-01", "2024-06-30",
                            "2025-08-01T12:00:00Z", folder+"25000002/report.htm", folder+"24000002/report.htm",
                            "Revenue", (value, None, None, "8.50"))
    return memory.Priority(earlier(candidate, "10.00"), earlier(holding, "20.00"), holding[0],
                           "Check customer renewals.", "Revenue growth", True, "2026-12-20", "",
                           "2025-08-05T10:00:00Z")


def test_shortlist_separates_two_needed_changes_and_recalculates_with_unsaved_criteria(
        tmp_path, portfolio, monkeypatch):
    all_names, _, _, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    tracked, checks = portfolio
    sheet = save_positions("local", tracked, all_names.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, holding, candidate, other = (p.identity for p in all_names.positions)
    for k in (candidate, other):
        records[k] = _research(k, _context(_linked_quarters), stamp)
        checks[k].update(filing_success_at=stamp, price_status="stale")
    old = _priority(candidate, holding)
    monkeypatch.setattr(memory, "load_priorities", lambda *a: ((old,), None))
    monkeypatch.setattr(store, "_now", lambda: datetime.fromisoformat("2025-08-03T10:00:00Z"))
    store.save(tmp_path, sheet.revision, None, ("5", "", "", ""), "")
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    store.save(tmp_path, sheet.revision, store.latest(tmp_path)[1], ("0", "", "", ""), "")
    original = store.history(tmp_path)
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.multiselect, "Unheld companies to review together").set_value([candidate, other])
    _open_shortlist(app)
    _widget(app.checkbox, "Check my research criteria against a holding").check()
    _open_shortlist(app)
    _widget(app.selectbox, "Holding to use as the reference").select(holding)
    _open_shortlist(app)
    assert not any(old.why in t.value for t in app.text)
    _widget(app.checkbox, "What changed since my research priorities?").check()
    _open_shortlist(app)
    title = "Why the shortlist changed"
    first, second = _table(app, title)
    assert first[2:] == ["Below", "Below", "Below", "Meets", "Both changes needed"]
    assert second[-1] == "No saved priority" and any(old.why in t.value for t in app.text)
    differences, = _table(app, "Changes behind the research filter")
    assert differences[1:] == ["+5.00 pp", "0.00 pp", "−10.00 pp", "0.00 pp", "+20.00 pp", "+10.00 pp"]
    _widget(app.text_input, "Minimum gap · Revenue growth").input("-10")
    _open_shortlist(app)
    assert _table(app, title)[0][-1] == "New criteria alone suffice"
    checks[candidate]["filing_comparison_incomplete"] = True
    _open_shortlist(app)
    result = _table(app, title)[0]
    assert result[3] == result[5] == "Unknown" and "stays open" in result[-1]
    assert store.history(tmp_path) == original


def test_criteria_never_backdate_and_revisions_cannot_masquerade_as_a_later_period():
    previous = _priority(("FIRST", "0000007654"), ("OTHER", "0000009876"))
    old = previous.candidate, previous.holding
    then = store.Criteria(("1", "", "", ""), "", "2025-08-04T12:00:00Z")
    same_time = replace(then, minimums=("-11", "", "", ""), saved_at=previous.saved_at)
    assert compare(previous, old, [then, same_time], same_time)[-1] == "New criteria alone suffice"
    assert compare(previous, old, [same_time], same_time)[-1] == "No earlier criteria on file"
    revised = replace(old[0], values=("50.00", None, None, "10.00")), old[1]
    assert "saved period changed" in compare(previous, revised, [then], same_time)[-1]
    later = tuple(replace(p, start="2025-07-01", end="2025-09-30", prior_start="2024-07-01",
                          prior_end="2024-09-30", accepted="2025-11-01T00:00:00Z") for p in revised)
    assert compare(previous, later, [then], same_time)[-1] == "Either change alone"
    assert compare(previous, later, [then], then)[-1] == "New filings alone suffice"
    missing = replace(then, minimums=("0", "1", "", ""))
    assert compare(previous, later, [then], missing)[-1] == "Incomplete comparison"
