"""In-app risk checks on synthetic positions, only from complete current evidence."""
from dataclasses import replace
from datetime import timedelta

import pytest

from src.holdings_analytics import analyze_holdings
from src.holdings_profile import Position, PositionSnapshot
from src.holdings_risk_alerts import risk_readings
from test_holdings_analytics import _check
from test_holdings_beta import DATES
from test_holdings_review_ui import _NOW


RULES = dict(largest="39.99", top_two="69.99", drawdown="9.99", spy_beta="0.999", qqq_beta="0")


def _sample(*, shares=(4, 3, 2, 1), dates=DATES, decline=10):
    stocks = tuple(Position(t, f"{i:010}", n) for i, (t, n) in enumerate(zip(("AAA", "BBB", "CCC", "DDD"), shares), 1))
    bars = [(d, 100 - decline if d == DATES[-3] else 100) for d in dates]
    checks = {s.identity: dict(_check(s, bars.copy()), last_split=None) for s in stocks}
    funds = dict(SPY=bars.copy(), QQQ=[(d, 200 - p) for d, p in bars])
    result = analyze_holdings(stocks, checks, today=_NOW.date(), benchmarks=funds, positions_as_of=DATES[-2])
    return result, checks, funds


def _read(*sample, rules=RULES):
    return risk_readings(rules, *sample, now=_NOW, confirmed=True)


def _concentration(fault=None):
    stocks = tuple(Position(ticker, f"{i:010}", 5 - i) for i, ticker in enumerate(("AAA", "BBB", "CCC", "DDD"), 1))
    old = PositionSnapshot(stocks, DATES[-2], True)
    latest = PositionSnapshot((replace(stocks[0], shares=8), *stocks[1:]), DATES[-1], True)
    checks = {p.identity: dict(_check(p, [(DATES[-2], 100), (DATES[-1], 150 if p == stocks[0] else 100)]),
                               last_split=None) for p in stocks}
    if fault == "reversal":
        old = replace(old, positions=(replace(stocks[1], shares=20), *stocks[2:]))
    elif fault == "one":
        old = replace(old, positions=stocks[:1])
    elif fault == "unconfirmed":
        old = replace(old, confirmed=False)
    elif fault == "changed issuer":
        new_id = replace(stocks[0], sec_cik="0000000055")
        old = replace(old, positions=(new_id, *stocks[1:]))
        checks[new_id.identity] = checks[stocks[0].identity].copy()
    elif fault in ("removed", "removed missing", "removed premature", "removed split"):
        latest = replace(latest, positions=latest.positions[:-1])
        if fault == "removed missing":
            checks.pop(stocks[-1].identity)
        elif fault == "removed premature":
            checks[stocks[-1].identity]["price_success_at"] = DATES[-1] + "T20:59:00Z"
        elif fault == "removed split":
            checks[stocks[-1].identity]["last_split"] = DATES[-1]
    result = analyze_holdings(latest.positions, checks, today=_NOW.date(), positions_as_of=latest.as_of)
    history = (old, latest)
    if fault == "recent only":
        history = (latest,)
    elif fault == "newer correction":
        history = (old, replace(old, confirmed=False), latest)
    elif fault == "mismatched sheet":
        history = (old, replace(latest, positions=stocks))
    elif fault == "changed price":
        checks[stocks[0].identity]["closes"][0] = (DATES[-2], 5)
    limits = {"largest": "66.67", "top_two": "85"} if fault == "reversal" else {"largest": "40", "top_two": "70"}
    return risk_readings(limits, result, checks, {}, now=_NOW, confirmed=True, history=history)


def test_concentration_prices_opening_shares_first_then_explains_the_remaining_change():
    alerts = _concentration()
    assert all(hit for hit, _ in alerts.values())
    for key, expected in [("largest", ("AAA 40.00%", "66.67%", "Prices +10.00 pp", "Recorded shares +16.67 pp")),
                          ("top_two", ("AAA + BBB 70.00%", "83.33%", "Prices +5.00 pp", "Recorded shares +8.33 pp"))]:
        assert all(s in alerts[key][1] for s in (*expected, DATES[-2], "Newly above"))


def test_re_rank_both_closes_and_use_the_current_limit_including_equality():
    alerts = _concentration("reversal")
    assert all(hit is False and "Back within limit" in text for hit, text in alerts.values())
    assert "BBB 86.96%" in alerts["largest"][1] and "Recorded shares −20.29 pp" in alerts["largest"][1]
    assert "BBB + CCC 95.65%" in alerts["top_two"][1]
    assert "Recorded shares +20.59 pp" in _concentration("removed")["largest"][1]
    single = _concentration("one")
    assert "Above at both closes" in single["largest"][1]
    assert "Recorded shares" not in single["top_two"][1]


@pytest.mark.parametrize("fault", ["recent only", "unconfirmed", "newer correction", "changed issuer",
                                    "mismatched sheet", "changed price", "removed missing", "removed premature",
                                    "removed split"])
def test_weak_prior_evidence_does_not_cancel_a_verified_current_concentration_alert(fault):
    for hit, text in _concentration(fault).values():
        assert hit and "Newly above" not in text and "Recorded shares" not in text and DATES[-2] not in text


def test_four_stock_alerts_use_current_shares_and_exact_lookbacks():
    results = _read(*_sample())
    assert [results[k][0] for k in RULES] == [True, True, True, True, False]
    for key, values in {"largest": ("40.00%", "AAA"), "top_two": ("70.00%", "AAA", "BBB"),
                        "drawdown": ("10.00%", DATES[-22]), "spy_beta": ("1.000", "SPY", DATES[-64]),
                        "qqq_beta": ("QQQ", DATES[-64])}.items():
        assert all(value in results[key][1] for value in (*values, RULES[key], DATES[-1]))


def test_zero_move_and_actual_limit_share_the_same_decimal_boundary_and_rounding():
    from src import holdings_review as view
    from src.holdings_scenarios import _scenario, _summary

    # 8001 of 20000 shares at the same price is exactly 40.005%.
    sample = _sample(shares=(8001, 6000, 4000, 1999))
    result, checks, _ = sample
    limits = {"largest": "40"}
    actual, detail = _read(*sample, rules=limits)["largest"]
    assert not actual and "40.00%" in detail
    assert "40.00%" in view.overview(result) and "40.01%" not in view.overview(result)
    scenario = _scenario(result, dict.fromkeys(checks, "0"))
    html = _summary(scenario, result["as_of"], True, limits)
    assert "AAA · 40.00%" in html and "Within limit 40.00%" in html


def test_tied_largest_and_second_place_do_not_pick_arbitrary_trigger_names():
    from src import holdings_review as view

    sample = _sample(shares=(3, 3, 3, 1))
    readings = _read(*sample, rules={"largest": "29", "top_two": "59"})
    assert "1 of AAA, BBB, CCC (tied)" in readings["largest"][1]
    assert "2 of AAA, BBB, CCC (tied)" in readings["top_two"][1]
    html = view.overview(sample[0])
    assert "AAA, BBB, CCC" in html and "30.00%" in html and "AAA accounts for" not in html


def test_equality_and_subdisplay_noise_do_not_trigger_and_unset_rules_do_not_compute():
    sample = _sample(shares=(4.0001, 3, 2, 1), decline=10.0001)
    rules = dict(largest="40", top_two="70", drawdown="10", spy_beta="1")
    assert all(hit is False for hit, _ in _read(*sample, rules=rules).values())
    assert _read(None, None, None, rules={}) == {}


@pytest.mark.parametrize("fault", ["history", "unverified", "newer", "provisional", "expired", "split",
                                    "unknown", "missing", "before close", "currency", "changed", "weight"])
def test_no_live_signals_when_position_or_closing_evidence_is_unreliable(fault):
    result, checks, funds = _sample()
    first = next(iter(checks.values()))
    if fault == "history":
        result["historical"] = True
    elif fault == "unverified":
        result["history_unverified"] = True
    elif fault == "newer":
        result["positions_as_of"] = "2026-12-16"
    elif fault == "split":
        first["split_review_date"] = DATES[-1]
    elif fault == "unknown":
        del first["last_split"]
    elif fault == "missing":
        checks.pop(next(iter(checks)))
    elif fault == "before close":
        first["price_success_at"] = DATES[-1] + "T20:59:59Z"
    elif fault == "currency":
        first["currency"] = "CAD"
    elif fault == "changed":
        first["closes"][-1] = (DATES[-1], 200)
        first["close"] = 200
    elif fault == "weight":
        result["positions"][0]["weight_pct"] = 71
    now = _NOW + timedelta(days=12) if fault == "expired" else _NOW
    held = risk_readings(RULES, result, checks, funds, now=now, confirmed=fault != "provisional")
    assert held.keys() == RULES.keys()
    assert all(hit is None and reason for hit, reason in held.values())


@pytest.mark.parametrize("case", ["equal", "above", "later correction", "wrong shares", "no opening"])
def test_beta_limit_uses_both_confirmed_mixes_at_display_precision_or_latest_alone(case):
    from test_holdings_beta import HISTORY

    stocks = tuple(Position(t, f"{i:010}", 5 - i) for i, t in enumerate(("AAA", "BBB", "CCC", "DDD"), 1))
    old = PositionSnapshot(stocks, HISTORY[-22], True)
    latest = PositionSnapshot(stocks, HISTORY[-2], True)
    history = (old, latest)
    if case == "later correction":
        history = (old, replace(old, confirmed=False), latest)
    elif case == "wrong shares":
        history = (old, replace(latest, positions=stocks[1:]))
    elif case == "no opening":
        history = (latest,)
    result, checks, funds = _sample(dates=HISTORY)
    funds["SPY"][3] = (HISTORY[3], 97)
    for status in checks.values():
        status["closes"][3] = (HISTORY[3], 97)
    limit = "0.999" if case == "above" else "1"
    hit, detail = risk_readings({"spy_beta": limit}, result, checks, funds, now=_NOW, confirmed=True,
                                history=history)["spy_beta"]
    assert hit == (case == "above")
    if case in ("equal", "above"):
        assert ("Above at both closes" if hit else "Within limit at both closes") in detail
        assert "Recorded shares 0.000" in detail and HISTORY[-22] in detail
    else:
        assert "both closes" not in detail and HISTORY[-22] not in detail


def test_single_stock_has_no_top_two_and_a_flat_basket_has_zero_decline():
    readings = _read(*_sample(shares=(1,), decline=0), rules=dict(largest="90", top_two="90", drawdown="0"))
    assert readings["largest"][0] is True
    assert readings["top_two"][0] is None
    assert readings["drawdown"][0] is False and "0.00%" in readings["drawdown"][1]


@pytest.mark.parametrize("problem", ["common gap", "revised close", "shifted date", "short beta", "fund gap"])
def test_one_bad_lookback_does_not_erase_other_readings(problem):
    result, checks, funds = _sample(dates=DATES[:-7] + DATES[-6:] if problem == "common gap" else DATES)
    first = next(iter(checks.values()))
    if problem == "revised close":
        first["closes"][-3] = (DATES[-3], 80)
    elif problem == "shifted date":
        first["closes"][DATES.index("2026-11-27")] = ("2026-11-26", 100)
    elif problem == "short beta":
        first["closes"] = first["closes"][-63:]
    elif problem == "fund gap":
        funds["QQQ"].pop(-40)
    readings = _read(result, checks, funds)
    assert readings["largest"][0] and readings["top_two"][0]
    assert readings["drawdown"][0] is (True if problem in ("short beta", "fund gap") else None)
    assert readings["qqq_beta"][0] is None
    assert readings["spy_beta"][0] is (True if problem == "fund gap" else None)
