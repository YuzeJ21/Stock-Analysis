"""Pre-save fits must retain outcomes that clear, survive or become unmeasurable."""
from dataclasses import replace
from datetime import date, timedelta

from src import holdings_review_ui
from src.holdings_analytics import analyze_holdings
from src.holdings_gap_followup import review, outcome
from src.holdings_sessions import close_time
from test_holdings_analytics import _check
from test_holdings_beta import A, B, HISTORY, FUNDS
from test_holdings_business_review import _table, _widget
from test_holdings_linked_shortfalls import _idea
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def _series():
    prices = FUNDS["SPY"].copy()
    for i in (71, 73, 74):
        prices[i] = HISTORY[i], prices[i][1]-10
    return prices


def _data():
    checks = {p.identity: dict(_check(p, _series()), last_split=None) for p in (A, B)}
    original = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=FUNDS, positions_as_of=HISTORY[62])
    stamp = close_time(date.fromisoformat(HISTORY[73]))
    return _idea((A, B), stamp), original, checks


def test_save_at_a_close_excludes_the_spanning_session_and_fit_ignores_newer_returns():
    link, original, checks = _data()
    sample, issue = review(link, original, checks, FUNDS, _NOW)
    assert not issue and sample.dates[68:71] == HISTORY[73:76]
    hits = sample.joint(("AAA", "BBB"), ("SPY",))
    assert outcome(hits) == (2, 0, "No longer recurring") and 5 not in hits
    assert sample.dates[-1] == HISTORY[79]
    for p in (A, B):
        checks[p.identity]["closes"][82] = HISTORY[82], 75.
    updated = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=FUNDS, positions_as_of=HISTORY[62])
    assert review(link, updated, checks, FUNDS, _NOW)[0] == sample
    assert outcome((0, 1, 6, 7)) == (2, 2, "Still recurring")
    assert outcome((6, 8)) == (0, 2, "New recurrence")


def test_short_history_and_partial_post_save_periods_are_unscored():
    link, original, checks = _data()
    for index, message in ((79, "Waiting"), (60, "outside")):
        late = _idea((A, B), close_time(date.fromisoformat(HISTORY[index])))
        item, issue = review(late, original, checks, FUNDS, _NOW)
        assert not item and message in issue
    changed = replace(link.links[0], sec_cik="0000000111")
    assert review(replace(link, links=(changed, link.links[1])), original, checks, FUNDS, _NOW)[0] is None
    checks[B.identity]["closes"].pop(8)
    assert review(link, original, checks, FUNDS, _NOW)[0] is None


def test_reviewed_link_can_show_zero_subsequent_misses_without_any_current_pair_signal(
        tmp_path, portfolio, monkeypatch):
    from src import holdings_hypothesis_store as store

    profile, original, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    stamp = close_time(date.fromisoformat(HISTORY[73])).astimezone(_NOW.tzinfo)
    group = replace(original[0][0], saved_at=(stamp+timedelta(minutes=1)).isoformat())
    monkeypatch.setattr(store, "load_hypotheses", lambda root: ((group,), (1,)))
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (FUNDS, ()))
    for p in profile.positions:
        prices = _series() if p in profile.positions[:2] else FUNDS["SPY"]
        portfolio[1][p.identity].update(closes=prices, close=prices[-1][1], last_split=None)
    app = _open(tmp_path)
    _section(app, "Stress test")
    app.checkbox(key="hp-adjusted").check().run()
    app.checkbox(key="hp-gap-links").check().run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([group.saved_at]).run()
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    _widget(app.checkbox, "Which pairs still fell short in the first five full sessions after saving?").check().run()
    assert _table(app, "Did the same pairs keep falling short?")[0][:4] == [
        "FICT / MOCK", "2", "0", "No longer recurring"]
    days = _table(app, "Fixed comparison for FICT / MOCK vs SPY")
    assert len(days) == 10 and days[4][0] == HISTORY[73] and days[5][0] == HISTORY[75]
