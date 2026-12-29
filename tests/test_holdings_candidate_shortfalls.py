"""Synthetic alternatives use the same held-only portfolio dates and daily weights."""
from dataclasses import replace

import pytest

from src import holdings_candidate_shortfalls
from src.holdings_adjusted_moves import Move, adjusted_windows
from src.holdings_analytics import analyze_holdings
from src.holdings_candidate_shortfalls import compare_candidates, substitution
from test_holdings_adjusted_moves import _sample
from test_holdings_analytics import _check
from test_holdings_beta import A, B, OLD, HISTORY, FUNDS
from test_holdings_review_ui import _NOW, _html
from test_holdings_risk_mix import _weight_rows
from test_holdings_watchlist_fit import _open_shortlist, _shortlist_app

pytest_plugins = ("test_holdings_review_ui",)


def test_flat_portfolio_and_identical_substitute_can_miss_the_fit_without_a_loss():
    a = replace(A, shares=1)
    bars = {}
    for p, close in ((a, 113), (B, 87)):
        path = FUNDS["SPY"].copy()
        path[63:65] = [(HISTORY[63], 100), (HISTORY[64], close)]
        bars[p.identity] = dict(_check(p, path), last_split=None)
    result = analyze_holdings((a, B), bars, today=_NOW.date(), benchmarks=FUNDS, positions_as_of=HISTORY[-1])
    windows, _ = adjusted_windows(result, bars, FUNDS, now=_NOW)
    w = windows["SPY"]
    actual, gap = substitution(w, w.stocks[a.ticker], a.ticker, 0)
    assert actual == w.basket[0].actual == 0
    assert gap == w.basket[0].gap < 0


def test_substitution_changes_actual_and_residual_separately_with_the_prior_weight():
    result, bars, funds = _sample()
    windows, _ = adjusted_windows(result, bars, funds, now=_NOW)
    w = windows["SPY"]
    company = replace(A, ticker="CCC", sec_cik="0000000040")
    # Flat prices have a different earlier relationship with the fund.
    bars[company.identity] = dict(_check(company, [(d, 50) for d in HISTORY]), last_split=None)
    candidates, issues = compare_candidates(w, [company], bars, _NOW)
    assert not issues
    actual, gap = substitution(w, candidates["CCC"], A.ticker, 0)
    w0 = 2 / 6
    assert actual == pytest.approx(w.basket[0].actual - w0 * 75 / 103)
    assert gap == pytest.approx(w.basket[0].gap + w0 * 25 / 103)
    assert actual < w.basket[0].actual and gap > w.basket[0].gap
    assert tuple(k for k in w.stocks) == (A.ticker, B.ticker, OLD.ticker)


def test_shortlist_traces_common_misses_rechecks_candidate_and_holds_missing_basket(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    app, profile, _, first, second = _shortlist_app(tmp_path, portfolio, monkeypatch)
    _, sample, funds = _sample()
    calls = []

    def read(**kwargs):
        calls.append(kwargs)
        return funds, ("SPY · Fictional source",)

    monkeypatch.setattr(holdings_candidate_shortfalls, "benchmark_review", read)
    for p, path in zip((*profile.positions, first, second),
                       (sample[A.identity]["closes"], sample[B.identity]["closes"],
                        sample[OLD.identity]["closes"], sample[A.identity]["closes"]), strict=True):
        checks[p.identity].update(closes=path.copy(), close=path[-1][1], last_split=None)
    _open_shortlist(app)
    assert not calls
    next(w for w in app.checkbox if w.label == "How did candidates move when my portfolio fell short?").check()
    _open_shortlist(app)
    assert calls[0] == dict(profile_key="local", project_root=tmp_path, today=_NOW.date())
    def rows():
        return _weight_rows(_html(app), "Candidates on portfolio shortfall days vs SPY")
    original = rows()
    assert [row[:3] for row in original] == [[first.ticker, "0 of 2", "1 of 2"],
                                            [second.ticker, "2 of 2", "1 of 2"]]
    next(w for w in app.selectbox if w.label == "Compare at this holding’s prior weight").select("MOCK")
    _open_shortlist(app)
    assert "One-day alternatives to MOCK" in _html(app)
    assert f"Portfolio gaps on {HISTORY[65]}" in _html(app)
    checks[first.identity]["closes"].pop(3)
    _open_shortlist(app)
    assert rows() == original[1:]
    assert any(first.ticker in c.value and "85" in c.value for c in app.caption)
    checks[profile.positions[1].identity]["price_url"] = checks[first.identity]["price_url"]
    _open_shortlist(app)
    assert not rows() and "One-day alternatives" not in _html(app)
    from src.holdings_profile import load_position_profile
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_perfect_fit_does_not_label_a_down_day_as_a_portfolio_shortfall(tmp_path, portfolio, monkeypatch):
    _, checks = portfolio
    app, *_ = _shortlist_app(tmp_path, portfolio, monkeypatch)
    for row in checks.values():
        row.update(closes=FUNDS["SPY"].copy(), close=FUNDS["SPY"][-1][1], last_split=None)
    monkeypatch.setattr(holdings_candidate_shortfalls, "benchmark_review", lambda **kw: (FUNDS, ()))
    next(w for w in app.checkbox if w.label == "How did candidates move when my portfolio fell short?").check()
    _open_shortlist(app)
    assert any("No portfolio shortfall" in c.value for c in app.caption)
    assert "Candidates on portfolio shortfall days" not in _html(app)


def test_shortfall_changes_partition_days_but_new_losses_can_overlap_or_occur_alone():
    original = (Move(1, 2), Move(-3, -2), Move(0, 0), Move(1, 1), Move(0, 0))
    alternative = (Move(1, 1), Move(-1, 0), Move(2, 3), Move(-1, -2), Move(-2, 1))
    assert holdings_candidate_shortfalls._transitions(original, alternative) == (
        (0,), (1,), (2, 4), (3,), (3, 4))


def test_shortlist_exposes_new_shortfalls_even_when_original_never_missed(tmp_path, portfolio, monkeypatch):
    _, checks = portfolio
    app, profile, _, first, second = _shortlist_app(tmp_path, portfolio, monkeypatch)
    for row in checks.values():
        row.update(closes=FUNDS["SPY"].copy(), close=FUNDS["SPY"][-1][1], last_split=None)
    # Original portfolio follows 103 to 104. Replacing a third of it cuts the return by 1/3 or 10 pp.
    for candidate, price in ((first, 102.97), (second, 73.10)):
        checks[candidate.identity]["closes"][-1] = (HISTORY[-1], price)
        checks[candidate.identity]["close"] = price
    monkeypatch.setattr(holdings_candidate_shortfalls, "benchmark_review", lambda **kw: (FUNDS, ()))
    next(w for w in app.checkbox if w.label == "How did candidates move when my portfolio fell short?").check()
    _open_shortlist(app)
    held = profile.positions[0].ticker
    next(w for w in app.selectbox if w.label == "Compare at this holding’s prior weight").select(held)
    _open_shortlist(app)
    assert "One-day alternatives" not in _html(app)
    assert _weight_rows(_html(app), f"All 21 days in place of {held}") == [
        [first.ticker, "0", "0", "1", "20", "0", "−0.33 pp"],
        [second.ticker, "0", "0", "1", "20", "1", "−10.00 pp"]]
    evidence = f"Alternative on {HISTORY[-1]}"
    assert _weight_rows(_html(app), evidence)[-1] == [
        f"Portfolio with {second.ticker}", "−9.03%", "+0.97%", "−10.00 pp"]
    assert any(HISTORY[-2] in c.value and "33.33%" in c.value for c in app.caption)
    events = next(w for w in app.selectbox if w.label.startswith("Inspect new shortfalls"))
    events.select(f"{first.ticker} · {HISTORY[-1]} · New shortfall")
    _open_shortlist(app)
    assert _weight_rows(_html(app), evidence)[-1] == [
        f"Portfolio with {first.ticker}", "+0.64%", "+0.97%", "−0.33 pp"]
    for candidate in (first, second):
        checks[candidate.identity].update(closes=FUNDS["SPY"].copy(), close=104)
    _open_shortlist(app)
    assert not _weight_rows(_html(app), evidence)
    assert _weight_rows(_html(app), f"All 21 days in place of {held}") == [
        [p.ticker, "0", "0", "0", "21", "0", "—"] for p in (first, second)]
