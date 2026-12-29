"""Use a previous watchlist lesson only while its two original comparisons still verify."""
from dataclasses import replace
from types import SimpleNamespace

from src import holdings_priority_analogies as analogies, holdings_research_priority as memory
from src.holdings_candidate_history import matched, series
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_watchlist_fit import WatchlistResearch, latest_statement
from test_holdings_analytics import A, B
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_changes import _priority
from test_holdings_candidate_history import _history
from test_holdings_fundamentals import _context
from test_holdings_priority_history import _decisions
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _open_shortlist, _research, _shared_filing_setup


def test_matches_original_choices_then_requires_the_actual_next_review(monkeypatch):
    earlier, later, verified = _decisions()
    profile = SimpleNamespace(confirmed=True, unmatched=(), positions=(B,))
    watchlist = {p.identity: (p, None, lambda: None) for p in (A, B)}
    draft = _priority(("NEW", "0000000017"), B.identity)
    copies = dict(zip(earlier.pair, zip(*verified), strict=True))
    monkeypatch.setattr(analogies, "series", lambda key, *_: copies[key])

    def lookup(row=draft, history=(earlier, later)):
        return analogies.examples(history, (row.candidate, row.holding), row.metric, row.above, row.focus,
                                  profile, watchlist, _NOW)

    (item,), skipped = lookup()
    assert not skipped and item.test.main == "Newly met" and item.test.other == "No longer met"
    assert item.action == "Switched" and item.following.lesson == later.lesson
    assert lookup(earlier) == ((), 0)
    assert lookup(replace(draft, focus=draft.candidate.ticker)) == ((), 0)
    assert lookup(replace(draft, above=False)) == ((), 0)
    assert lookup(replace(draft, metric="Operating margin")) == ((), 0)
    assert lookup(replace(draft, candidate=replace(draft.candidate, values=draft.holding.values))) == ((), 0)
    assert lookup(replace(draft, candidate=replace(draft.candidate, definition="Sales"),
                          holding=replace(draft.holding, definition="Sales"))) == ((), 0)
    changed = replace(earlier, above=False, saved_at="2025-10-31T20:00:00Z", lesson="Wait for more evidence.")
    assert lookup(history=(earlier, changed, later)) == ((), 1)
    assert lookup(history=(earlier,)) == ((), 0)
    copies[A.identity] = copies[A.identity][:1]
    assert lookup() == ((), 1)
    profile.positions = (A, B)
    assert lookup() == ((), 0)


def test_draft_reopens_evidence_and_withdraws_approval_when_other_filings_change(tmp_path, portfolio, monkeypatch):
    whole, _, _, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    tracked, checks = portfolio
    profile = save_positions("local", tracked, whole.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, held, earlier, candidate = whole.positions

    def previous(facts, filings):
        _history(facts, filings)
        rows = facts["Revenues"]["units"]["USD"]
        rows[1]["val"], rows[2]["val"] = 110, 145

    def today(facts, filings):
        _history(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 120

    def validated(issuer, modifier):
        key = issuer.identity
        saved, inv = records[key] = _research(key, _context(modifier), stamp)
        checks[key].update(filing_success_at=stamp, price_status="stale")
        statement, issue = latest_statement(issuer, saved, inv, checks[key], "Checked", _NOW)
        assert not issue
        return series(key, WatchlistResearch(statement, issue, (saved,), inv), _NOW)

    current, prior, _ = matched(validated(earlier, previous), validated(held, _history))
    validated(candidate, today)
    old = memory.Priority(*prior, held.ticker, "Hold back until renewal dates.", "Revenue growth",
                          True, "2026-12-20", "", "2025-10-30T20:00:00Z")
    later = replace(old, candidate=current[0], holding=current[1], focus=earlier.ticker, why="Check pricing.",
                    lesson="I missed recurring revenue.", saved_at="2025-11-06T21:00:00Z")
    monkeypatch.setattr(memory, "load_priorities", lambda *a: ((old, later), None))
    writes = []
    monkeypatch.setattr(memory, "save_priority", lambda *a, **kw: writes.append(kw))
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.selectbox, "Unheld company to compare").select(candidate.identity)
    _open_shortlist(app)
    _widget(app.selectbox, "Compare research priority against a holding").select(held.identity)
    _open_shortlist(app)
    _widget(app.checkbox, "Record where to spend research time").check()
    _open_shortlist(app)
    note = "Test whether new contracts are sustainable."
    _widget(app.selectbox, "Research first").select(held.ticker)
    _widget(app.text_input, "Why this priority?").input(note)
    _widget(app.selectbox, "Measure to revisit").select("Revenue growth")
    _widget(app.selectbox, f"Revisit if {candidate.ticker} is").select("Above "+held.ticker)
    _widget(app.date_input, "Revisit research priority on (ET)").set_value(_NOW.date())
    _open_shortlist(app)
    assert not _table(app, analogies.TITLE) and not any(later.lesson in t.value for t in app.text)
    _widget(app.checkbox, "What did I learn from similar watchlist choices?").check()
    _open_shortlist(app)
    row, = _table(app, analogies.TITLE)
    assert row[:2] == [earlier.ticker, held.ticker] and row[-3:] == ["Newly met", "—", "Switched"]
    assert any(later.lesson in t.value for t in app.text)
    assert len(_table(app, "Reports behind the earlier lesson")) == 8
    confirm = "I checked the pair, evidence and revisit condition"
    _widget(app.checkbox, confirm).check()
    _open_shortlist(app)
    _widget(app.button, "Save research priority").click()
    checks[earlier.identity]["filing_comparison_incomplete"] = True
    _open_shortlist(app)
    assert not _table(app, analogies.TITLE) and not any(later.lesson in t.value for t in app.text)
    assert not _widget(app.checkbox, confirm).value and not writes
    assert _widget(app.text_input, "Why this priority?").value == note
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
