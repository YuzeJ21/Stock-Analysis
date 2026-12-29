"""Which comparative filing actually accompanied each change in research attention?"""
from dataclasses import replace
from datetime import datetime

from src import holdings_research_priority as memory
from src.holdings_candidate_history import matched, series
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_watchlist_fit import WatchlistResearch, latest_statement
from test_holdings_analytics import A, B, _check
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_changes import _priority
from test_holdings_candidate_history import _history
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _open_shortlist, _research, _shared_filing_setup


def _decisions():
    initial = _priority(A.identity, B.identity)
    dates = dict(start="2025-07-01", end="2025-09-30", prior_start="2024-07-01", prior_end="2024-09-30")
    new = (replace(initial.candidate, **dates, accepted="2025-11-03T22:11:00Z",
                   values=("25.00", None, None, "4.00")),
           replace(initial.holding, **dates, accepted="2025-11-04T22:11:00Z"))
    first = memory.ChallengedPriority(**dict(vars(initial), saved_at="2025-10-30T20:00:00Z",
        candidate=replace(initial.candidate, values=("10.00", None, None, "10.00")),
        counter_metric="Operating margin", alternative="Service revenue may persist."))
    next_save = memory.Priority(*new, A.ticker, "Compare service sales.", first.metric, False, first.due,
                                "The gap reversed.", "2025-11-06T21:00:00Z")
    return first, next_save, (new, (first.candidate, first.holding))


def test_only_the_owner_choice_with_its_own_verified_subsequent_pair_counts():
    from src.holdings_priority_history import replay

    initial, last, verified = _decisions()
    repeat = replace(initial, saved_at="2025-10-31T20:00:00Z", lesson="Same figures.")
    unchanged, tested, open_case = replay((initial, repeat, last), verified[0], verified, _NOW)
    assert unchanged.status == "Same reports" and unchanged.test.main == "Open"
    assert tested.status == "Later pair" and tested.test.main == "Newly met"
    assert tested.test.other == "No longer met" and tested.action == "Switched"
    assert open_case.action == "Still open" and open_case.test.main == "Open"
    assert replay((initial,), verified[0], verified, _NOW)[0].test.main == "Newly met"
    changed = replace(initial, candidate=replace(initial.candidate, source=initial.candidate.prior_source))
    assert replay((changed, last), verified[0], verified, _NOW)[0].status == "Unverified"
    assert replay((initial, last), verified[0], verified[1:], _NOW)[0].test.other == "Open"
    # A later period which one business disclosed before the original decision cannot be credited to it.
    late = replace(initial, saved_at="2025-11-04T01:00:00Z")
    assert replay((late, last), verified[0], verified, _NOW)[0].test.main == "Open"
    corrected = replace(initial, candidate=replace(initial.candidate, values=("15.00", None, None, "10.00")),
                        saved_at=last.saved_at)
    assert replay((initial, corrected), verified[0], verified, _NOW)[0].test.main == "Open"


def test_price_intervals_begin_strictly_after_choice_and_separate_each_report_from_other_days():
    from src.holdings_priority_history import moves, replay

    initial, last, verified = _decisions()
    now = datetime.fromisoformat("2025-11-07T22:00:00Z")
    case = replay((initial, last), verified[0], verified, now)[0]
    days = ["2025-10-30", "2025-10-31", "2025-11-03", "2025-11-04", "2025-11-05", "2025-11-06", "2025-11-07"]
    candidate = _check(A, list(zip(days, [50, 100, 120, 150, 120, 132, 198])))
    held = _check(B, [(day, 100) for day in days])
    checks = {A.identity: dict(candidate, last_split=None), B.identity: dict(held, last_split=None)}

    def run(item):
        return moves(item, (A, B), checks, days[0], now)

    rows, issue = run(case)
    assert not issue
    assert [(r.label, r.spread) for r in rows] == [
        ("Full interval", 32), ("Before both filings", 20), ("Filing · AAA", 25),
        ("Filing · BBB", -20), ("After both filings", 10)]
    assert (rows[0].start, rows[0].end) == (days[1], days[5])
    unverified = replay((initial, last), verified[0], (), now)[0]
    rows, issue = run(unverified)
    assert not issue and len(rows) == 1 and rows[0].spread == 32
    checks[B.identity]["last_split"] = days[2]
    assert not run(case)[0]
    checks[B.identity]["last_split"] = None
    checks[A.identity]["closes"].pop(2)
    assert not run(case)[0]


def test_after_an_early_close_and_holiday_the_first_visible_return_starts_next_session():
    from src.holdings_priority_history import moves, replay

    now = datetime.fromisoformat("2025-12-03T22:00:00Z")
    first, last, verified = _decisions()
    # Black Friday's early close is 18:00 UTC. The decision at that instant starts at Monday's close.
    first = replace(first, saved_at="2025-11-28T18:00:00Z")
    last = replace(last, saved_at="2025-12-03T19:00:00Z")
    item = replay((first, last), verified[0], verified, now)[0]
    bars = [("2025-11-28", 50), ("2025-12-01", 100), ("2025-12-02", 110), ("2025-12-03", 140)]
    checks = {p.identity: dict(_check(p, bars), last_split=None) for p in (A, B)}
    (row,), issue = moves(item, (A, B), checks, "2025-11-01", now)
    assert not issue and (row.start, row.end, row.candidate, row.spread) == ("2025-12-01", "2025-12-02", 10, 0)


def test_pair_reopens_the_lesson_without_prices_and_drops_changed_evidence(tmp_path, portfolio, monkeypatch):
    from src.holdings_priority_history import TITLE

    whole, _, _, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    tracked, checks = portfolio
    profile = save_positions("local", tracked, whole.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, held, candidate, _ = whole.positions

    def changed(facts, filings):
        _history(facts, filings)
        rows = facts["Revenues"]["units"]["USD"]
        rows[1]["val"], rows[2]["val"] = 110, 145

    def validated(issuer, modifier):
        key = issuer.identity
        saved, inv = records[key] = _research(key, _context(modifier), stamp)
        checks[key].update(filing_success_at=stamp, price_status="stale")
        statement, issue = latest_statement(issuer, saved, inv, checks[key], "Checked", _NOW)
        assert not issue
        return series(key, WatchlistResearch(statement, issue, (saved,), inv), _NOW)

    current, prior, _ = matched(validated(candidate, changed), validated(held, _history))
    original = memory.Priority(*prior, held.ticker, "Customer retention may suffer.", "Revenue growth",
                               True, "2026-12-20", "", "2025-10-30T20:00:00Z")
    later = replace(original, candidate=current[0], holding=current[1], focus=candidate.ticker,
                    why="Review pricing.", lesson="I missed recurring revenue.", saved_at="2025-11-06T21:00:00Z")
    monkeypatch.setattr(memory, "load_priorities", lambda *a: ((original, later), None))
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.selectbox, "Unheld company to compare").select(candidate.identity)
    _open_shortlist(app)
    _widget(app.selectbox, "Compare research priority against a holding").select(held.identity)
    _open_shortlist(app)
    assert not _table(app, TITLE)
    _widget(app.checkbox, "Review earlier research decisions for this pair").check()
    _open_shortlist(app)
    closed, active = _table(app, TITLE)
    assert "Switched" in closed and "Newly met" in closed and "Still open" in active
    assert any(original.why in t.value for t in app.text)
    assert any("Next lesson" in t.value and later.lesson in t.value for t in app.text)
    assert any("Price comparison unavailable" in c.value for c in app.caption)
    from src.holdings_sessions import trailing_sessions
    for p in (candidate, held):
        bars = [(day, 110 if p == candidate and day >= "2025-11-04" else 100)
                for day in trailing_sessions(_NOW.date(), 300)]
        checks[p.identity].update(_check(p, bars), last_split=None)
    _open_shortlist(app)
    title = "Prices during this research decision"
    assert _table(app, title)[0][-1] == "+10.00 pp"
    assert any(f"{candidate.ticker} led by 10.00 pp" in t.value for t in app.text)
    checks[held.identity]["filing_comparison_incomplete"] = True
    _open_shortlist(app)
    assert "Unverified" in _table(app, TITLE)[0] and "Newly met" not in _table(app, TITLE)[0]
    assert len(_table(app, title)) == 1 and any("No filing windows assigned" in c.value for c in app.caption)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
