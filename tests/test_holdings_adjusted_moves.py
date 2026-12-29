"""A held-out month after an earlier fit, with no real holdings or price requests."""
from datetime import timedelta
from statistics import covariance, variance

import pytest

from src import holdings_review_ui
from src.holdings_adjusted_moves import adjusted_windows, compare_pairs
from src.holdings_analytics import analyze_holdings
from src.holdings_beta import measure_beta
from test_holdings_analytics import _check
from test_holdings_beta import A, B, OLD, HISTORY, FUNDS
from test_holdings_review_ui import _NOW, _html, _open, _section

pytest_plugins = ("test_holdings_review_ui",)


def _sample():
    fund = FUNDS["SPY"]
    # Both track the fund until the last 21 returns. One shared shortfall on
    # a gain, then one on a loss. A third position offsets the second loss.
    bars = {}
    for p, offset in ((A, 1), (B, 2), (OLD, -2)):
        prices = fund.copy()
        prices[64] = HISTORY[64], 104 - offset * .25
        prices[65] = HISTORY[65], 100 - offset
        bars[p.identity] = dict(_check(p, prices), last_split=None)
    funds = {key: prices.copy() for key, prices in FUNDS.items()}
    result = analyze_holdings((A, B, OLD), bars, today=_NOW.date(), benchmarks=funds, positions_as_of=HISTORY[-1])
    return result, bars, funds


def test_later_shocks_cannot_influence_fit_and_full_opening_weights_reconcile():
    windows, issues = adjusted_windows(*_sample(), now=_NOW)
    assert not issues
    window = windows["SPY"]
    assert window.dates == HISTORY
    pair = compare_pairs(window)["AAA / BBB"]
    assert pair.below == (0, 1) and pair.down_below == (1,)
    assert pair.raw is not None and pair.adjusted > .99
    assert window.stocks["AAA"].beta == pytest.approx(1)
    assert window.stocks["BBB"].intercept == pytest.approx(0)
    assert window.stocks["BBB"].moves[1].fitted == pytest.approx(-400 / 104)
    total = 103.75 * 2 + 103.50 + 104.50 * 3
    actual = 100 * ((99 * 2 + 98 + 102 * 3) / total - 1)
    assert window.basket[1].actual == pytest.approx(actual)
    assert window.basket[1].gap == pytest.approx(actual + 400 / 104)
    expected = 100 * ((99 * 2 + 98) - (103.75 * 2 + 103.5) * 100 / 104) / total
    assert pair.contributions[1] == pytest.approx(expected)
    assert pair.contributions[1] < 0 < window.basket[1].gap
    assert pair.worst == 1 and window.dates[-21:][pair.worst] == HISTORY[65]


def test_nonzero_intercept_and_exact_fit_do_not_create_phantom_joint_misses():
    result, bars, funds = _sample()
    for p in (A, B):
        bars[p.identity].update(_check(p, FUNDS["SPY"].copy()))
    result = analyze_holdings((A, B, OLD), bars, today=_NOW.date(), benchmarks=funds, positions_as_of=HISTORY[-1])
    windows, _ = adjusted_windows(result, bars, funds, now=_NOW)
    pair = compare_pairs(windows["SPY"])["AAA / BBB"]
    assert pair.raw == pytest.approx(1) and pair.adjusted is None and pair.down
    assert not pair.below and pair.worst is None
    def rates(path):
        return [100 * (b / a - 1) for (_, a), (_, b) in zip(path[:63], path[1:64])]
    x, y = rates(funds["QQQ"]), rates(funds["SPY"])
    beta = covariance(y, x) / variance(x)
    fit = windows["QQQ"].stocks["AAA"]
    assert fit.beta == pytest.approx(beta)
    assert fit.intercept == pytest.approx((sum(y) - beta * sum(x)) / 63)
    assert abs(fit.intercept) > 0.001


def test_incomplete_training_window_and_failed_fund_leave_other_measures_intact():
    result, bars, funds = _sample()
    funds["QQQ"].pop(2)
    windows, issues = adjusted_windows(result, bars, funds, now=_NOW)
    assert list(windows) == ["SPY"] and "QQQ" in issues[0]
    funds["QQQ"] = FUNDS["QQQ"].copy()
    funds["QQQ"][0:63] = [(d, FUNDS["QQQ"][63][1]) for d in HISTORY[:63]]
    windows, issues = adjusted_windows(result, bars, funds, now=_NOW)
    assert list(windows) == ["SPY"] and "variation" in issues[0]
    bars[A.identity]["closes"].pop(12)
    assert not adjusted_windows(result, bars, funds, now=_NOW)[0]
    assert "SPY" in measure_beta(result, bars, funds, now=_NOW)[1]


def test_historical_review_requires_original_evidence_and_identical_recent_paths():
    result, bars, funds = _sample()
    later = _NOW + timedelta(days=12)
    for row in bars.values():
        row.update(price_status="stale", original_price_status="checked", price_success_at=_NOW.isoformat())
    result = analyze_holdings((A, B, OLD), bars, today=later.date(), benchmarks=funds,
                              positions_as_of=HISTORY[-1], historical=True)
    assert len(adjusted_windows(result, bars, funds, now=later)[0]) == 2
    bars[A.identity]["closes"][-4] = (HISTORY[-4], 91)
    assert not adjusted_windows(result, bars, funds, now=later)[0]
    bars[A.identity]["closes"][-4] = FUNDS["SPY"][-4]
    bars[A.identity].pop("original_price_status")
    assert not adjusted_windows(result, bars, funds, now=later)[0]


def test_select_pair_and_session_then_lose_one_fund(tmp_path, portfolio, monkeypatch):
    _, checks = portfolio
    _, bars, funds = _sample()
    paths = [row["closes"] for row in bars.values()] + [funds["SPY"]]
    for check, path in zip(checks.values(), paths, strict=True):
        check.update(closes=path.copy(), close=path[-1][1], last_split=None)
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    app = _open(tmp_path)
    _section(app, "Stress test")
    app.checkbox(key="hp-adjusted").check().run()
    assert not app.exception and "Joint shortfalls vs SPY" in _html(app)
    app.selectbox(key="hp-adjusted-pair").select("FICT / MOCK").run()
    assert not app.exception and "FICT / MOCK vs SPY" in _html(app)
    assert app.selectbox(key="hp-adjusted-date").value == HISTORY[65]
    app.selectbox(key="hp-adjusted-date").select(HISTORY[64]).run()
    assert not app.exception and f"Portfolio gaps on {HISTORY[64]}" in _html(app)
    assert "Both gained" in " ".join(c.value for c in app.caption)
    funds["SPY"].pop(5)
    app.run()
    assert not app.exception and "Joint shortfalls vs SPY" not in _html(app)
    assert "Joint shortfalls vs QQQ" in _html(app)
