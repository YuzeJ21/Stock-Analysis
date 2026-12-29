"""Replacing one stock can eliminate one repeat pair but create another."""
from dataclasses import replace

import pytest

from src import holdings_candidate_shortfalls
from src.holdings_adjusted_moves import Move, adjusted_windows
from src.holdings_candidate_pairs import _row, overlap, partner_days
from src.holdings_profile import load_position_profile
from test_holdings_adjusted_moves import _sample
from test_holdings_beta import A, B, OLD
from test_holdings_business_review import _table, _widget
from test_holdings_review_ui import _NOW, portfolio as portfolio
from test_holdings_watchlist_fit import _open_shortlist, _shortlist_app


def _fit(window, misses):
    return replace(window.stocks["AAA"], moves=tuple(Move(-1 if i in misses else 0, 0) for i in range(21)))


def test_pair_turnover_counts_each_date_and_weight_once_and_requires_the_same_partner():
    w = adjusted_windows(*_sample(), now=_NOW)[0]["SPY"]
    w = replace(w, stocks={"AAA": _fit(w, [0, 1]), "BBB": _fit(w, [0, 1]), "OLD": _fit(w, [1, 2])})
    before = overlap(w, "AAA", w.stocks["AAA"])
    assert before[1].partners == ("BBB", "OLD")
    assert before[1].weight == pytest.approx(1) and before[1].effect == pytest.approx(-1)
    alt = _fit(w, [1, 2])
    after = overlap(w, "AAA", alt)
    assert _row("ALT", before, after, ["BBB", "OLD"])[1:6] == (1, 1, 1, "BBB", "OLD")
    other = replace(w, stocks={**w.stocks, "BBB": _fit(w, [2]), "OLD": _fit(w, [1])})
    both = overlap(w, "AAA", alt, other, alt)
    assert partner_days(both, "BBB") == set() and partner_days(both, "OLD") == {1}
    assert overlap(w, "AAA", alt, other, None) is None
    assert overlap(w, "AAA", alt, replace(other, dates=other.dates[:-1]), alt) is None
    assert overlap(w, "AAA", _fit(w, [])) == {}


def test_alternative_overlap_workflow_rechecks_dual_fits_and_preserves_the_position_sheet(
        tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    app, profile, _, first, second = _shortlist_app(tmp_path, portfolio, monkeypatch)
    _, bars, funds = _sample()
    monkeypatch.setattr(holdings_candidate_shortfalls, "benchmark_review", lambda **kw: (funds, ()))
    held, peer = profile.positions
    for p, sample in zip((held, peer, first, second), (A, B, OLD, A), strict=True):
        path = bars[sample.identity]["closes"].copy()
        checks[p.identity].update(closes=path, close=path[-1][1], last_split=None)
    _widget(app.checkbox, "How did candidates move when my portfolio fell short?").check()
    _open_shortlist(app)
    _widget(app.selectbox, "Compare at this holding’s prior weight").select(held.ticker)
    _open_shortlist(app)
    _widget(app.checkbox, "Would a candidate remove or create recurring joint shortfalls?").check()
    _open_shortlist(app)
    title = f"Recurring overlaps in place of {held.ticker}"
    assert [r[:6] for r in _table(app, title)] == [
        [f"Keep {held.ticker}", "0", "2", "0", "—", "—"],
        [first.ticker, "2", "0", "0", peer.ticker, "—"],
        [second.ticker, "0", "2", "0", "—", "—"]]
    _widget(app.checkbox, "Require the same two stocks to fall short vs both SPY and QQQ").check()
    _open_shortlist(app)
    _widget(app.selectbox, "Trace a change in joint shortfalls").select(first.ticker)
    _open_shortlist(app)
    assert _table(app, "Which holdings would overlap instead?") == [
        [peer.ticker, "2", "0", "2", "0", "0", "No longer recurring"]]
    assert [r[4] for r in _table(app, "Joint dates before and after substitution")] == ["—", "—"]
    checks[first.identity].update(price_status="stale")
    _open_shortlist(app)
    assert not _table(app, title) and not _table(app, "Joint dates before and after substitution")
    _widget(app.selectbox, "Compare at this holding’s prior weight").select(held.ticker)
    _open_shortlist(app)
    _widget(app.checkbox, "Would a candidate remove or create recurring joint shortfalls?").check()
    _open_shortlist(app)
    assert [r[0] for r in _table(app, title)] == [f"Keep {held.ticker}", second.ticker]
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
