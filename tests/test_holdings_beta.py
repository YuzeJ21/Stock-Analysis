"""Synthetic exposures over 63 exact US stock sessions, distinct from short-window risk."""
from datetime import timedelta
from math import fsum
from statistics import covariance, variance

import pytest

from src import holdings_review_ui
from src.holdings_analytics import analyze_holdings
from src.holdings_profile import Position, PositionSnapshot, position_windows, save_positions
from src.holdings_sessions import trailing_sessions
from test_holdings_analytics import _check
from test_holdings_review_ui import _NOW, _html, _open, _section


pytest_plugins = ("test_holdings_review_ui",)
DATES = [str(d) for offset in range(104, -1, -1) if (d := _NOW.date() - timedelta(days=offset)).weekday() < 5
         and str(d) not in ("2026-09-07", "2026-11-26")]
A, B = Position("AAA", "0000000010", 2), Position("BBB", "0000000020", 1)
FUND = [(day, 100 + i % 4) for i, day in enumerate(DATES)]
HEDGE = [(day, 200 - i % 4) for i, day in enumerate(DATES)]


def _sample():
    checks = {p.identity: dict(_check(p, bars.copy()), last_split=None) for p, bars in [(A, FUND), (B, HEDGE)]}
    funds = {"SPY": FUND.copy(), "QQQ": HEDGE.copy()}
    result = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=funds, positions_as_of=DATES[-2])
    return result, checks, funds


def _measure(*args, now=_NOW):
    from src.holdings_beta import measure_beta
    return measure_beta(*args, now=now)


def test_daily_opening_weights_preserve_offsets_and_reconcile_to_each_benchmark():
    dates, fits, issues = _measure(*_sample())
    assert not issues and dates == tuple(DATES[-64:])
    for symbol, fund in [("SPY", FUND), ("QQQ", HEDGE)]:
        beta, parts = fits[symbol]
        prices = [value for _, value in fund[-64:]]
        x = [b/a - 1 for a, b in zip(prices, prices[1:])]
        stocks = [400 + i % 4 for i in range(len(DATES) - 64, len(DATES))]
        y = [b/a - 1 for a, b in zip(stocks, stocks[1:])]
        expected = covariance(y, x) / variance(x)
        assert beta == pytest.approx(expected)
        assert parts["AAA"] == pytest.approx(2 * expected)
        assert parts["BBB"] == pytest.approx(-expected)
        assert fsum(parts.values()) == pytest.approx(beta)
    assert fits["SPY"][0] > 0 and fits["QQQ"][0] < 0


@pytest.mark.parametrize("problem", ["short", "common missing", "extra holiday", "split", "unknown", "unverified",
                                     "source", "time", "revised", "stale"])
def test_no_portfolio_beta_from_short_or_inconsistent_histories(problem):
    result, checks, funds = _sample()
    row = checks[A.identity]
    if problem == "short":
        row["closes"] = row["closes"][-63:]
    elif problem == "common missing":
        for bars in [*funds.values(), *(r["closes"] for r in checks.values())]:
            bars.pop(-40)
    elif problem == "extra holiday":
        row["closes"].append(("2026-11-26", 100))
        row["closes"].sort()
    elif problem == "split":
        row["last_split"] = DATES[-35]
    elif problem == "unknown":
        del row["last_split"]
    elif problem == "unverified":
        result["history_unverified"] = True
    elif problem == "source":
        row["price_url"] = checks[B.identity]["price_url"]
    elif problem == "time":
        row["price_success_at"] = DATES[-1] + "T19:59:59Z"
    elif problem == "revised":
        row["closes"][-4] = DATES[-4], 55
    elif problem == "stale":
        row["price_status"] = "stale"
    _, fits, issues = _measure(result, checks, funds)
    assert not fits and issues


@pytest.mark.parametrize("problem", ["flat", "constant growth", "gap", "missing", "duplicates", "revised"])
def test_bad_fund_never_removes_an_independent_beta(problem):
    result, checks, funds = _sample()
    if problem == "flat":
        funds["QQQ"] = [(d, 100) for d in DATES]
    elif problem == "constant growth":
        funds["QQQ"] = [(d, 2.0 ** i) for i, d in enumerate(DATES[-64:])]
    elif problem == "gap":
        funds["QQQ"].pop(-34)
    elif problem == "missing":
        del funds["QQQ"]
    elif problem == "revised":
        funds["QQQ"][-4] = DATES[-4], 160
    else:
        funds["QQQ"].insert(23, funds["QQQ"][23])
    if problem in ("flat", "constant growth"):
        result = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=funds, positions_as_of=DATES[-2])
    _, fits, issues = _measure(result, checks, funds)
    assert list(fits) == ["SPY"] and len(issues) == 1 and "QQQ" in issues[0]
    if problem in ("flat", "constant growth"):
        assert "variation" in issues[0]


def test_zero_portfolio_beta_keeps_opposing_stock_contributions():
    _, checks, funds = _sample()
    first = Position(A.ticker, A.sec_cik, 1)
    result = analyze_holdings((first, B), checks, today=_NOW.date(), benchmarks=funds, positions_as_of=DATES[-2])
    _, fits, issues = _measure(result, checks, funds)
    assert not issues
    beta, parts = fits["SPY"]
    assert beta == 0 and parts["AAA"] > 0 and parts["BBB"] == pytest.approx(-parts["AAA"])


def test_expired_closes_qualify_only_when_explicitly_opened_as_history():
    _, checks, funds = _sample()
    now = _NOW + timedelta(days=12)
    for row in checks.values():
        row.update(price_status="stale", original_price_status="checked", price_success_at=_NOW.isoformat())
    result = analyze_holdings((A, B), checks, today=now.date(), benchmarks=funds,
                              positions_as_of=DATES[-2], historical=True)
    _, fits, issues = _measure(result, checks, funds, now=now)
    assert not issues and len(fits) == 2


def test_four_holdings_show_both_betas_and_preserve_21_session_risk_if_older_history_is_lost(
        tmp_path, portfolio, monkeypatch):
    _, checks = portfolio
    for status in checks.values():
        status.update(last_split=None, closes=FUND.copy(), close=FUND[-1][1])
    monkeypatch.setattr(holdings_review_ui, "benchmark_review",
                        lambda **kw: ({"SPY": FUND, "QQQ": HEDGE}, ("SPY · test source",)))
    app = _open(tmp_path)
    _section(app, "Stress test")
    app.checkbox(key="hp-beta").check().run()
    assert not app.exception
    html = _html(app)
    assert "Beta contributions over 63 sessions" in html
    assert all(text in html for text in ("0.100", "0.200", "0.300", "0.400", "1.000", "SPY", "QQQ"))
    assert any(DATES[-64] in c.value and "Provisional" in c.value for c in app.caption)
    next(iter(checks.values()))["closes"].pop(-41)
    app.run()
    assert not app.exception
    assert "Beta contributions over 63 sessions" not in _html(app)
    assert "Stock risk over 21 sessions" in _html(app)
    assert any("64" in c.value and "FICT" in c.value for c in app.caption)


HISTORY = trailing_sessions(_NOW.date(), 85)
EQUITY = [(day, 100 + (i % 5) * (3 if i < 21 else 1)) for i, day in enumerate(HISTORY)]
INVERSE = [(day, 200 - i % 5) for i, day in enumerate(HISTORY)]
FUNDS = {"SPY": [(day, 100 + i % 5) for i, day in enumerate(HISTORY)], "QQQ": INVERSE}
OLD = Position("OLD", "0000000030", 3)


def _trend_sample():
    checks = {p.identity: dict(_check(p, bars.copy()), last_split=None)
              for p, bars in [(A, EQUITY), (B, INVERSE), (OLD, INVERSE)]}
    funds = {symbol: bars.copy() for symbol, bars in FUNDS.items()}
    result = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=funds, positions_as_of=HISTORY[-1])
    return result, checks, funds


def _trends(result, checks, funds, *, prior=(A, OLD), confirmed=True, now=_NOW):
    from src.holdings_beta import beta_trends

    history = (PositionSnapshot(prior, HISTORY[-22], confirmed), PositionSnapshot((A, B), HISTORY[-1], True))
    opening = position_windows(history, result["horizons"])["21"]["opening"]
    dates, fits, issues = _measure(result, checks, funds, now=now)
    assert len(fits) == 2 and not issues
    return beta_trends(result, checks, funds, dates, fits, opening=opening, confirmed=True, now=now)


def _expected_beta(fund, inverse_shares, window):
    def rates(prices):
        return [b / a - 1 for a, b in zip(prices, prices[1:])]

    x = rates([v for _, v in fund[window]])
    y = rates([2 * a + inverse_shares * b for (_, a), (_, b) in zip(EQUITY[window], INVERSE[window])])
    return covariance(y, x) / variance(x)


def test_beta_trend_separates_rolling_windows_from_replacing_a_holding():
    trends, issues = _trends(*_trend_sample())
    assert not issues
    for symbol, fund in FUNDS.items():
        before = _expected_beta(fund, 3, slice(64))
        repriced = _expected_beta(fund, 3, slice(-64, None))
        latest = _expected_beta(fund, 1, slice(-64, None))
        trend = trends[symbol]
        assert trend.earlier == pytest.approx(before)
        assert trend.window_effect == pytest.approx(repriced - before)
        assert trend.share_effect == pytest.approx(latest - repriced)
        assert trend.change == pytest.approx(latest - before)
        assert trend.change == pytest.approx(trend.window_effect + trend.share_effect)


def test_unconfirmed_prior_only_compares_fixed_latest_shares():
    result, checks, funds = _trend_sample()
    del checks[OLD.identity]
    trends, issues = _trends(result, checks, funds, confirmed=False)
    assert not issues
    for symbol, trend in trends.items():
        assert trend.earlier == pytest.approx(_expected_beta(funds[symbol], 1, slice(64)))
        assert trend.share_effect is None and trend.window_effect == trend.change


def test_contribution_changes_reconcile_including_added_removed_and_unchanged_stocks():
    trends, issues = _trends(*_trend_sample())
    assert not issues
    for symbol, trend in trends.items():
        parts = trend.contributions
        assert set(parts) == {"AAA", "BBB", "OLD"}
        assert parts["OLD"].latest == 0 and parts["OLD"].share_effect == -parts["OLD"].repriced
        assert parts["BBB"].earlier == parts["BBB"].repriced == parts["BBB"].window_effect == 0
        assert parts["BBB"].latest == parts["BBB"].share_effect
        # AAA has unchanged shares, but its weight changes when other holdings change.
        assert parts["AAA"].share_effect != 0
        for attr in ("earlier", "window_effect", "repriced", "share_effect", "latest", "change"):
            assert fsum(getattr(p, attr) for p in parts.values()) == pytest.approx(getattr(trend, attr))
        fund = [v for _, v in FUNDS[symbol][-64:]]
        rates = [v / u - 1 for u, v in zip(fund, fund[1:])]
        basket = [a * 2 + b for (_, a), (_, b) in zip(EQUITY[-64:], INVERSE[-64:])]
        stock = [b for _, b in INVERSE[-64:]]
        changes = [(b - a) / v for a, b, v in zip(stock, stock[1:], basket)]
        assert parts["BBB"].share_effect == pytest.approx(covariance(changes, rates) / variance(rates))


def test_missing_older_closes_do_not_appear_as_zero_stock_contributions():
    result, checks, funds = _trend_sample()
    funds["QQQ"] = funds["QQQ"][-64:]
    trends, issues = _trends(result, checks, funds)
    assert issues
    for part in trends["QQQ"].contributions.values():
        assert part.earlier is part.window_effect is part.change is None
        assert part.share_effect is not None
    fixed, _ = _trends(result, checks, funds, confirmed=False)
    assert list(fixed) == ["SPY"]
    assert all(part.share_effect is None for part in fixed["SPY"].contributions.values())


@pytest.mark.parametrize("issue", ["old gap", "short fund", "flat fund"])
def test_older_gaps_keep_independent_share_effects_and_other_fund(issue):
    result, checks, funds = _trend_sample()
    if issue == "old gap":
        checks[OLD.identity]["closes"].pop(3)
    elif issue == "short fund":
        funds["QQQ"] = funds["QQQ"][-64:]
    else:
        funds["QQQ"][:64] = [(day, 100) for day in HISTORY[:64]]
        result = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=funds, positions_as_of=HISTORY[-1])
    trends, issues = _trends(result, checks, funds)
    assert issues and len(trends) == 2
    for symbol, trend in trends.items():
        assert trend.share_effect is not None
        if symbol == "QQQ" or issue == "old gap":
            assert trend.earlier is trend.window_effect is trend.change is None
        else:
            assert trend.change is not None


@pytest.mark.parametrize("problem", ["split", "missing", "source", "timestamp", "reassigned"])
def test_removed_holding_needs_verified_identity_and_closes(problem):
    result, checks, funds = _trend_sample()
    removed = checks[OLD.identity]
    prior = (A, OLD)
    if problem == "split":
        removed.pop("last_split")
    elif problem == "missing":
        removed["closes"].pop(-32)
    elif problem == "source":
        removed["price_url"] = checks[B.identity]["price_url"]
    elif problem == "timestamp":
        removed["price_success_at"] = HISTORY[-1] + "T18:30:00Z"
    else:
        conflict = Position(B.ticker, OLD.sec_cik, 3)
        checks[conflict.identity] = checks[B.identity]
        prior = (A, conflict)
    trends, issues = _trends(result, checks, funds, prior=prior)
    assert not trends and issues


def test_historical_trend_rechecks_the_original_receipt_for_removed_shares():
    _, checks, funds = _trend_sample()
    now = _NOW + timedelta(days=12)
    for status in checks.values():
        status.update(price_status="stale", original_price_status="checked", price_success_at=_NOW.isoformat())
    result = analyze_holdings((A, B), checks, today=now.date(), benchmarks=funds,
                              positions_as_of=HISTORY[-1], historical=True)
    trends, issues = _trends(result, checks, funds, now=now)
    assert not issues and all(t.change is not None for t in trends.values())
    checks[OLD.identity].pop("original_price_status")
    trends, issues = _trends(result, checks, funds, now=now)
    assert not trends and "historical" in issues[0]


def test_unchanged_confirmed_shares_have_zero_effect_at_both_funds():
    trends, issues = _trends(*_trend_sample(), prior=(A, B))
    assert not issues and len(trends) == 2
    for trend in trends.values():
        assert trend.share_effect == 0 and trend.window_effect == trend.change


def test_four_stock_trend_reopens_and_loses_only_the_earlier_fund_window(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    shares = tuple(Position(t, cik, i) for i, (t, cik) in enumerate(checks, 1))
    for i, p in enumerate(shares):
        checks[p.identity].update(_check(p, EQUITY if i else INVERSE), last_split=None)
    save_positions("local", tracked, shares, as_of=HISTORY[-22], project_root=tmp_path)
    latest = (Position(*shares[0].identity, 9), *shares[1:])
    save_positions("local", tracked, latest, as_of=HISTORY[-1], project_root=tmp_path)
    funds = {symbol: bars.copy() for symbol, bars in FUNDS.items()}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    app = _open(tmp_path)
    _section(app, "Stress test")
    app.checkbox(key="hp-beta").check().run()
    assert not app.exception
    assert "63-session beta trend" in _html(app) and "Share effect" in _html(app)
    assert any(HISTORY[-22] in c.value and "42 daily returns" in c.value for c in app.caption)
    app.selectbox(key="hp-beta-contributions").select("QQQ").run()
    assert not app.exception
    detail = next(n.proto.body for n in app.get("html") if "Change in beta contributions vs QQQ" in n.proto.body)
    assert all(p.ticker in detail for p in shares)
    funds["QQQ"].pop(4)
    app.run()
    assert not app.exception and "63-session beta trend" in _html(app)
    assert any("QQQ" in c.value and "85" in c.value for c in app.caption)
    assert "Beta contributions over 63 sessions" in _html(app)
    funds["QQQ"].pop(-38)
    app.run()
    assert not app.exception and "Change in beta contributions vs QQQ" not in _html(app)
    assert "63-session beta trend" in _html(app)
