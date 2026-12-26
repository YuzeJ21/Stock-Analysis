"""Synthetic price-only holdings calculations, with no quotes or broker requests."""

from dataclasses import replace
from datetime import date, timedelta
import json
from math import sqrt
from statistics import pstdev

import pytest

from src.config import AppConfig
from src.holdings_analytics import analyze_holdings, historical_close_day, opening_return
from src.holdings_profile import Position, PositionSnapshot
from src.online_company_prices import price_source_url


TODAY = date(2026, 8, 18)
DAYS = [str(TODAY - timedelta(days=n)) for n in range(34, -1, -1)
        if (TODAY - timedelta(days=n)).weekday() < 5][-22:]
A = Position("AAA", "0000000001", 2.5, 80)
B = Position("BBB", "0000000002", 5, 60)


def _check(position, bars):
    return dict(price_status="checked", currency="USD", close_date=bars[-1][0], close=bars[-1][1],
                price_url=price_source_url(position.ticker), closes=bars)


def _prices():
    # A earns $50, B loses $25. Equal starting values and unequal closing values.
    return {A.identity: _check(A, [(d, 100 + i) for i, d in enumerate(DAYS[:-1])] + [(DAYS[-1], 120)]),
            B.identity: _check(B, [(d, 50) for d in DAYS[:-1]] + [(DAYS[-1], 45)])}


def _review(checks, **kwargs):
    result = analyze_holdings((A, B), checks, today=TODAY, **kwargs)
    json.dumps(result, allow_nan=False)
    return result


def test_constant_shares_valuation_volatility_shock_and_relative_attribution():
    spy = [(day, 200) for day in DAYS[:-1]] + [(DAYS[-1], 230)]
    review = _review(_prices(), benchmarks={"SPY": spy},
                     config=AppConfig({"risk_rules": {"max_single_position_pct_default": 50},
                                       "portfolio_rules": {"classify_as_concentration_risk_if_position_pct_above": 60}}))
    assert review["as_of"] == DAYS[-1] and review["reason"] is None
    a, b = review["positions"]
    assert a["value"] == 300 and a["pnl"] == 100 and a["pnl_pct"] == 50
    assert b["value"] == 225 and b["pnl"] == -75 and b["pnl_pct"] == -25
    assert a["weight_pct"] == pytest.approx(300 / 525 * 100)
    assert a["concentrated"] and not b["concentrated"]
    assert a["shock_pnl"] == -60 and b["impact_pct"] == pytest.approx(-45 / 525 * 100)
    assert a["returns_pct"]["1"] == 0 and b["returns_pct"]["5"] == pytest.approx(-10)
    assert b["volatility_pct"] == pytest.approx(pstdev([0]*20 + [-.10]) * sqrt(252) * 100)
    totals = review["totals"]
    assert totals["value"] == 525 and totals["cost"] == 500 and totals["pnl"] == 25
    assert totals["shock_pnl"] == -105 and totals["pnl_pct"] == 5
    assert totals["volatility_pct"] is not None
    h = review["horizons"]["21"]
    assert (h["start"], h["end"]) == (DAYS[0], DAYS[-1])
    assert h["pnl"] == 25 and h["return_pct"] == pytest.approx(5)
    assert [c["contribution_pct"] for c in h["contributions"]] == pytest.approx([10, -5])
    benchmark = h["benchmarks"]["SPY"]
    assert benchmark["return_pct"] == pytest.approx(15)
    assert benchmark["gap_pct"] == pytest.approx(-10)
    assert benchmark["gap_usd"] == pytest.approx(-50)
    assert [c["gap_usd"] for c in benchmark["contributions"]] == pytest.approx([12.5, -62.5])
    assert sum(c["gap_pct"] for c in benchmark["contributions"]) == pytest.approx(benchmark["gap_pct"])
    assert h["benchmarks"]["QQQ"]["return_pct"] is None


@pytest.mark.parametrize("change", [
    {"price_status": "unavailable"}, {"price_status": "stale"}, {"price_status": "not_attempted"},
    {"currency": "CAD"}, {"close": False}, {"close": float("nan")}, {"close": 500},
    {"price_url": price_source_url("OTHER")}, {"close_date": "2026-08-19"},
])
def test_no_partial_totals_and_no_fallback_closes(change):
    checks = _prices()
    checks[B.identity].update(change)
    review = _review(checks)
    a, b = review["positions"]
    assert a["value"] == 300 and a["weight_pct"] is None
    assert b["value"] is None and b["reason"]
    assert review["totals"]["value"] is None and review["reason"]
    assert review["horizons"]["1"]["pnl"] is None
    assert review["correlations"] == []


def test_use_only_exact_issuer_and_shared_current_close():
    checks = _prices()
    checks[B.ticker, "0000000003"] = checks.pop(B.identity)
    assert _review(checks)["positions"][1]["close"] is None
    checks[B.identity] = _check(B, checks[A.identity]["closes"][:-1])
    review = _review(checks)
    assert all(row["value"] and row["concentrated"] is None for row in review["positions"])
    assert review["totals"]["value"] is None and review["as_of"] is None
    assert "date" in review["reason"].lower()
    old = analyze_holdings((A,), checks, today=TODAY + timedelta(days=8))
    assert old["positions"][0]["close"] is None


@pytest.mark.parametrize("index", [0, 5, -1])
def test_opening_mix_requires_the_same_verified_prices_for_shared_holdings(index):
    checks = {key: dict(status, last_split=None) for key, status in _prices().items()}
    report = _review(checks, positions_as_of=DAYS[-1])
    sheet = PositionSnapshot((replace(A, shares=5), B), DAYS[0], True)
    assert opening_return(sheet, report, "21", checks, today=TODAY)[0] == pytest.approx(10)
    changed = checks[A.identity]
    changed["closes"][index] = (DAYS[index], 1000)
    if index == -1:
        changed["close"] = 1000
    opening, reason = opening_return(sheet, report, "21", checks, today=TODAY)
    assert opening is None and reason
    if index != -1:
        assert opening_return(sheet, report, "5", checks, today=TODAY)[1] is None


def test_historical_replay_rejects_quantities_dated_after_the_common_close():
    checks = _prices()
    for status in checks.values():
        status.update(price_status="stale", original_price_status="checked",
                      price_success_at=DAYS[-1] + "T23:00:00Z")
    later = TODAY + timedelta(days=8)
    assert historical_close_day((A, B), checks, today=later, positions_as_of=DAYS[-1]) == TODAY
    assert historical_close_day((A, B), checks, today=later, positions_as_of=later.isoformat()) is None
    with pytest.raises(ValueError, match="historical review"):
        analyze_holdings((A, B), checks, today=later, historical=True, positions_as_of=later.isoformat())


@pytest.mark.parametrize("day,observed,valid", [
    ("2026-11-27", "17:59:59", False), ("2026-11-27", "18:00:00", True),
    ("2026-11-26", "22:00:00", False), ("2026-11-28", "22:00:00", False),
    ("2026-12-15", "20:59:59", False), ("2026-12-15", "21:00:00", True),
])
def test_current_and_historical_values_require_a_completed_session(day, observed, valid):
    today = date.fromisoformat(day)
    check = dict(_check(A, [(day, 100)]), price_success_at=f"{day}T{observed}Z", last_split=None)
    checks = {A.identity: check}
    result = analyze_holdings((A,), checks, today=today)
    assert result["totals"]["value"] == (250 if valid else None)
    check.update(price_status="stale", original_price_status="checked")
    later = today + timedelta(days=10)
    assert historical_close_day((A,), checks, today=later) == (today if valid else None)


def test_zero_and_unknown_basis_have_separate_cost_rules():
    known = replace(A, cost_basis=0)
    review = analyze_holdings((known, replace(B, cost_basis=None)), _prices(), today=TODAY)
    a, b = review["positions"]
    assert a["cost"] == 0 and a["pnl"] == 300 and a["pnl_pct"] is None
    assert b["cost"] is None and b["pnl"] is None and b["pnl_pct"] is None
    assert review["totals"]["pnl"] is None and review["totals"]["value"] == 525
    assert review["horizons"]["21"]["pnl"] == 25
    assert analyze_holdings((known,), _prices(), today=TODAY)["totals"]["pnl_pct"] is None


@pytest.mark.parametrize("stamp", [None, "malformed", "2026-08-19T00:15:00Z", "2026-08-18T19:59:59Z"])
def test_a_bad_receipt_loses_its_own_value_and_all_aggregates_but_keeps_the_other_stock(stamp):
    checks = _prices()
    checks[A.identity]["price_success_at"] = stamp
    report = _review(checks)
    assert report["totals"]["value"] is None and report["horizons"]["1"]["return_pct"] is None
    assert "regular close" in report["positions"][0]["reason"] and report["positions"][0]["value"] is None
    assert report["positions"][1]["value"] == 225 and report["positions"][1]["weight_pct"] is None


def test_zero_net_change_still_explains_both_holdings_and_keeps_subcent_prices():
    checks = _prices()
    checks[B.identity] = _check(B, [(DAYS[-2], 20.125), (DAYS[-1], 19.125)])
    checks[A.identity] = _check(A, [(DAYS[-2], 100), (DAYS[-1], 102.00000003)])
    review = _review(checks, shock_pct=-100)
    assert review["totals"]["value"] == 350.625
    assert review["totals"]["shock_pnl"] == -350.625
    horizon = review["horizons"]["1"]
    assert horizon["pnl"] == 0
    assert [entry["pnl"] for entry in horizon["contributions"]] == [5, -5]
    assert review["horizons"]["5"]["pnl"] is None
    assert review["totals"]["volatility_pct"] is None


def test_missing_intermediate_bar_holds_only_affected_windows():
    checks = _prices()
    bars = checks[A.identity]["closes"]
    bars.insert(0, (str(date.fromisoformat(DAYS[0]) - timedelta(days=1)), 99))
    del bars[-10]
    report = _review(checks)
    assert report["totals"]["value"] == 525 and report["totals"]["volatility_pct"] is None
    assert report["horizons"]["5"]["pnl"] is not None
    assert report["horizons"]["21"]["reason"] and not report["correlations"]
    assert report["positions"][0]["returns_pct"]["21"] is None


@pytest.mark.parametrize("missing,expected", [
    (-2, set()), (-4, {"1"}), (-10, {"1", "5"}),
])
def test_a_shared_missing_close_cannot_turn_multiple_sessions_into_one_return(missing, expected):
    checks = _prices()
    for status in checks.values():
        bars = status["closes"]
        bars.insert(0, ("2026-07-17", 100))
        bars.pop(missing)
    funds = {"SPY": checks[A.identity]["closes"], "QQQ": checks[B.identity]["closes"]}
    report = _review(checks, benchmarks=funds)
    assert report["totals"]["value"] == 525
    assert {k for k, h in report["horizons"].items() if h["pnl"] is not None} == expected
    assert not report["correlations"] and report["totals"]["drawdown_pct"] is None
    for position in report["positions"]:
        assert {k for k, change in position["returns_pct"].items() if change is not None} == expected
    for k, h in report["horizons"].items():
        if k not in expected:
            assert not h["contributions"] and h["benchmarks"]["SPY"]["gap_pct"] is None


@pytest.mark.parametrize("start,end", [("2026-11-25", "2026-11-27"), ("2025-01-08", "2025-01-10"),
                                       ("2026-07-02", "2026-07-06"), ("2026-12-24", "2026-12-28")])
def test_scheduled_closures_do_not_count_as_missing_prices(start, end):
    checks = {A.identity: _check(A, [(start, 50), (end, 55)])}
    result = analyze_holdings((A,), checks, today=date.fromisoformat(end))
    assert result["horizons"]["1"]["return_pct"] == pytest.approx(10)


def test_missing_or_invalid_benchmark_never_shortens_a_comparison():
    bars = _prices()[A.identity]["closes"]
    for damaged in (bars[1:], bars[:-1], bars[:5] + bars[6:], bars + bars[-1:], list(reversed(bars)),
                    bars[:2] + [(DAYS[2], float("inf"))] + bars[3:]):
        h = _review(_prices(), benchmarks={"SPY": damaged, "QQQ": bars})["horizons"]["21"]
        assert h["pnl"] == 25 and h["benchmarks"]["SPY"]["reason"]
        assert h["benchmarks"]["SPY"]["gap_pct"] is None
        assert h["benchmarks"]["QQQ"]["gap_pct"] == pytest.approx(-15)


def test_down_days_and_correlation_share_exact_intervals_and_flat_prices_have_no_correlation():
    checks = {p.identity: _check(p, [(d, 10 + (i % 2)) for i, d in enumerate(DAYS)]) for p in (A, B)}
    pair, = _review(checks)["correlations"]
    assert pair["down_together"] == 10 and pair["correlation"] == pytest.approx(1)
    checks[B.identity] = _check(B, [(d, 10) for d in DAYS])
    pair, = _review(checks)["correlations"]
    assert pair["correlation"] is None and pair["down_together"] == 0
    assert _review(checks)["horizons"]["21"]["return_pct"] == pytest.approx(100 * 2.5 / 75)


def test_bounds_and_empty_portfolio():
    assert analyze_holdings((), {}, today=TODAY)["totals"]["value"] is None
    for positions in ((A, A), (A, replace(B, sec_cik=A.sec_cik)), (A, replace(B, ticker=A.ticker))):
        with pytest.raises(ValueError):
            analyze_holdings(positions, _prices(), today=TODAY)
    for shock in (-101, True, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            _review(_prices(), shock_pct=shock)
