"""Offline stock-risk attribution over synthetic, fixed-share baskets."""

from datetime import timedelta
from math import sqrt
from statistics import correlation, pstdev
from types import SimpleNamespace

import pytest

from src.holdings_analytics import analyze_holdings
from src.holdings_profile import Position, PositionProfile
from src.holdings_review_ui import printable_review
from src.holdings_risk import _down_sessions, _drivers, render_holdings_risk
from test_holdings_analytics import A, B, DAYS, TODAY, _check


C = Position("CCC", "0000000003", 2)
D = Position("DDD", "0000000004", 1)


def _checks():
    # Total values 300 → 400 → 320 → 304 → 320. B partly offsets A on both losing days.
    prices = {A: [40, 80, 40, 32, 40], B: [20, 20, 24, 24.8, 24], C: [30], D: [40]}
    return {p.identity: dict(_check(p, list(zip(DAYS, path + [path[-1]] * 21))), last_split=None)
            for p, path in prices.items()}


def _review(checks, *, as_of=DAYS[-1]):
    return analyze_holdings((A, B, C, D), checks, today=TODAY, positions_as_of=as_of)


def _render(result, *, confirmed=True):
    output = []
    st = SimpleNamespace(html=output.append, caption=output.append)
    render_holdings_risk(st, result, confirmed=confirmed)
    return " ".join(output)


def test_down_days_use_each_funds_own_dates_and_previous_basket_weights():
    from src.holdings_risk import _gap_contributions

    spy = list(zip(DAYS, [100, 100, 90, 81, 100] + [100] * 17))
    qqq = list(zip(DAYS, [100, 90, 90] + [90] * 19))
    result = analyze_holdings((A, B, C, D), _checks(), today=TODAY, positions_as_of=DAYS[0],
                              benchmarks={"SPY": spy, "QQQ": qqq})
    window = result["horizons"]["21"]
    first, second = _down_sessions(window, "SPY")
    assert (first.day, second.day) == (DAYS[2], DAYS[3])
    assert first.fund == pytest.approx(-10) and second.fund == pytest.approx(-10)
    assert first.stocks == pytest.approx(-20) and second.stocks == pytest.approx(-5)
    assert first.contributions == pytest.approx({"AAA": -25, "BBB": 5, "CCC": 0, "DDD": 0})
    assert second.contributions == pytest.approx({"AAA": -6.25, "BBB": 1.25, "CCC": 0, "DDD": 0})
    assert _gap_contributions(window, first) == pytest.approx({"AAA": -20, "BBB": 7.5, "CCC": 1.5, "DDD": 1})
    assert _gap_contributions(window, second) == pytest.approx({"AAA": -3.125, "BBB": 5, "CCC": 1.875, "DDD": 1.25})
    for day in (first, second):
        assert sum(_gap_contributions(window, day).values()) == pytest.approx(day.gap)
    opposite, = _down_sessions(window, "QQQ")
    assert opposite.day == DAYS[1] and opposite.stocks == pytest.approx(100 / 3)
    assert sum(opposite.contributions.values()) == pytest.approx(opposite.stocks)


def test_benchmark_trend_uses_disjoint_sessions_and_reconciles_changes_in_contributions():
    from src.holdings_risk import DownSession, _benchmark_trend

    window = {"dates": DAYS, "holding_paths": {"AAA": {}, "BBB": {}}}
    days = (DownSession(DAYS[1], -20, -35, {"AAA": -34, "BBB": -1}),
            DownSession(DAYS[2], -1, -4, {"AAA": -6, "BBB": 2}),
            DownSession(DAYS[11], -3, 2, {"AAA": 1, "BBB": 1}),
            DownSession(DAYS[12], -5, -2, {"AAA": -1, "BBB": -1}))

    def rows(events):
        return {name: values for name, *values in _benchmark_trend(window, events)}

    report = rows(days)
    assert report["Fund fell"][:2] == ["2 of 10", "1 of 10"]
    assert report["Stocks also fell"] == ["1 of 2", "1 of 1", "—"]
    assert report["Avg fund"] == ["−2.00%", "−5.00%", "−3.00 pp"]
    assert report["Avg stocks"] == ["−1.00%", "−2.00%", "−1.00 pp"]
    assert report["Avg gap"] == ["+1.00 pp", "+3.00 pp", "+2.00 pp"]
    assert report["AAA contribution"] == ["−2.50 pp", "−1.00 pp", "+1.50 pp"]
    assert report["BBB contribution"] == ["+1.50 pp", "−1.00 pp", "−2.50 pp"]
    assert rows(days[:3])["Avg gap"] == ["+1.00 pp", "—", "—"]
    assert rows(days[3:])["AAA contribution"] == ["—", "−1.00 pp", "—"]
    assert rows(days[:1])["Avg stocks"] == ["—", "—", "—"]
    matched = DownSession(DAYS[2], (90 / 100 - 1) * 100, -10, {"AAA": -10, "BBB": 0})
    small = DownSession(DAYS[12], -10, -9.999, {"AAA": -10, "BBB": .001})
    assert rows((matched, small))["Avg gap"] == ["0.00 pp", "up <0.005 pp", "up <0.005 pp"]


def test_flat_benchmark_is_distinct_from_missing_intermediate_close_or_unverified_path():
    bars = [(day, 100) for day in DAYS]
    result = analyze_holdings((A, B, C, D), _checks(), today=TODAY, positions_as_of=DAYS[0],
                              benchmarks={"SPY": bars, "QQQ": bars[:4] + bars[5:]})
    window = result["horizons"]["21"]
    assert _down_sessions(window, "SPY") == ()
    assert _down_sessions(window, "QQQ") is None
    window["benchmarks"]["SPY"]["closes"] = (100,) * 21 + (0,)
    assert _down_sessions(window, "SPY") is None


def test_fixed_shares_attribute_volatility_and_two_distinct_losses():
    result = _review(_checks())
    vol, session, drawdown = _drivers(result)
    daily = [100/300, -80/400, -16/320, 16/304] + [0] * 17
    offset = [0, 20/400, 4/320, -4/304] + [0] * 17
    assert vol["BBB"] == pytest.approx(correlation(daily, offset) * pstdev(offset) * sqrt(252) * 100)
    assert vol["BBB"] < 0 and vol["AAA"] > result["totals"]["volatility_pct"]
    assert vol["CCC"] == vol["DDD"] == 0
    assert sum(vol.values()) == pytest.approx(result["totals"]["volatility_pct"])
    assert session["dates"] == (DAYS[1], DAYS[2])
    assert session["changes"] == {"AAA": -100, "BBB": 20, "CCC": 0, "DDD": 0}
    assert session["pct"] == pytest.approx(-20)
    assert drawdown["dates"] == (DAYS[1], DAYS[3])
    assert drawdown["changes"] == {"AAA": -120, "BBB": 24, "CCC": 0, "DDD": 0}
    assert drawdown["pct"] == pytest.approx(result["totals"]["drawdown_pct"])
    html = _render(result)
    assert "BBB + AAA" in html and "68.75%" in html and "3.46" in html
    assert "−20.00%" in html and "−24.00%" in html and "+$24.00" in html
    assert "−$96.00" in html and "−$80.00" in html and "constant shares" in html


def test_current_decline_and_recovery_use_different_denominators_and_include_offsets():
    result = _review(_checks())
    html = _render(result)
    assert "Current drawdown" in html and "−20.00%" in html and "−24.00%" in html
    assert "20 sessions below" in html and "Gain to recover" in html and "+25.00%" in html
    assert "16.67% of the loss recovered" in html
    current = html.split('aria-label="Changes from portfolio high"')[-1].split("</table>")[0]
    assert all(v in current for v in ("AAA", "−$100.00", "−25.00 pp", "BBB", "+$20.00", "+5.00 pp",
                                      "$400.00", "$320.00", "−$80.00", "−20.00 pp"))
    assert result["totals"]["drawdown_pct"] == pytest.approx(-24)


def test_private_report_separates_observed_recovery_from_price_shocks_and_checks_the_sheet():
    profile = PositionProfile((A, B, C, D), DAYS[-1], True, (), "private-revision")
    checks = _checks()
    result = _review(checks)
    html = printable_review(result, {}, profile).decode()
    section = html.split("<h2>Drawdown and recovery")[1].split("<h2>")[0]
    assert all(s in section for s in (DAYS[0], DAYS[-1], "fixed shares", "−24.00%", "−20.00%",
                                      "16.67% of the loss recovered", "+25.00%", "−$100.00", "+$20.00"))
    assert "private-revision" not in html and "Provisional" not in section
    assert "Price shock" not in section and "default-src 'none'" in html
    del checks[C.identity]["closes"][4]
    other = PositionProfile((A, B, C, Position(D.ticker, D.sec_cik, 2)), DAYS[-1], True, (), "other")
    for analysis, sheet in ((_review(checks), profile), (dict(result, history_unverified=True), profile),
                            (dict(result, unknown_splits=["DDD"]), profile), (result, other)):
        report = printable_review(analysis, {}, sheet).decode()
        assert "Drawdown and recovery" not in report and "Gain to recover" not in report


def test_recovery_to_a_tied_high_starts_a_new_clock_and_keeps_maximum_decline():
    checks = _checks()
    # AAA at 72 brings the four stocks back to $400 with a different mix.
    checks[A.identity]["closes"][-3] = (DAYS[-3], 72)
    html = _render(_review(checks))
    assert "2 sessions below" in html and DAYS[-3] in html
    assert f"Regained that high on {DAYS[-3]}" in html
    table = html.split('aria-label="Changes from portfolio high"')[-1].split("</table>")[0]
    assert "−$80.00" in table and "+$20.00" not in table
    checks[A.identity].update(close=72)
    checks[A.identity]["closes"][-1] = (DAYS[-1], 72)
    recovered = _render(_review(checks))
    assert "At the 21-session high" in recovered and "−24.00%" in recovered
    assert "Changes from portfolio high" not in recovered and "Gain to recover" not in recovered


def test_equal_high_with_a_new_mix_attributes_the_decline_from_the_latest_high():
    # Both 10¢ + 20¢ and 15¢ + 15¢ are 30¢. Then both holdings lose 5¢.
    checks = {p.identity: dict(_check(p, list(zip(DAYS, path, strict=True))), last_split=None)
              for p, path in ((A, [.04, .06] + [.04] * 20), (B, [.04, .03] + [.02] * 20))}
    result = analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[0])
    _, session, drawdown = _drivers(result)
    assert drawdown["dates"] == (DAYS[1], DAYS[2])
    assert drawdown["changes"] == pytest.approx({"AAA": -.05, "BBB": -.05})
    assert session == drawdown
    assert f"Worst decline {DAYS[1]} to {DAYS[2]}" in _render(result)


def test_equal_percentage_losses_keep_the_first_session_and_first_trough():
    # Both 30¢ to 20¢ and $1.50 to $1.00 lose one third.
    bars = list(zip(DAYS, [.12, .08, .60] + [.40] * 19, strict=True))
    checks = {A.identity: dict(_check(A, bars), last_split=None)}
    result = analyze_holdings((A,), checks, today=TODAY, positions_as_of=DAYS[0])
    _, session, drawdown = _drivers(result)
    for loss in (session, drawdown):
        assert loss["dates"] == (DAYS[0], DAYS[1])
        assert loss["changes"]["AAA"] == pytest.approx(-.10)
    assert f"Regained that high on {DAYS[2]}" in _render(result)


def test_decimal_ties_do_not_invent_a_drawdown_for_fractional_prices():
    checks = {}
    for p, start, finish in ((A, .04, .08), (B, .04, .02)):
        checks[p.identity] = dict(_check(p, [(day, finish if day == DAYS[-1] else start) for day in DAYS]),
                                  last_split=None)
    result = analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[0])
    html = _render(result)
    assert "At the 21-session high" in html and "−0.00%" not in html


def test_flat_basket_with_offsetting_daily_moves_has_no_spurious_loss_or_volatility_share():
    checks = {p.identity: dict(_check(p, [(d, 40 + scale * (i % 2)) for i, d in enumerate(DAYS)]),
                               last_split=None) for p, scale in ((A, 2), (B, -1))}
    result = analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[0])
    assert _drivers(result) == ({}, None, None)
    html = _render(result)
    assert "No down session" in html and "no measurable variation" in html
    assert "−$" not in html and "nan" not in html.lower()


def test_one_growing_holding_never_labels_a_gain_as_a_loss():
    check = dict(_check(A, [(day, 40 + i) for i, day in enumerate(DAYS)]), last_split=None)
    result = analyze_holdings((A,), {A.identity: check}, today=TODAY, positions_as_of=DAYS[0])
    vol, session, drawdown = _drivers(result)
    assert vol["AAA"] == pytest.approx(result["totals"]["volatility_pct"])
    assert not session and not drawdown
    html = _render(result)
    assert "Top two" not in html and "One stock" in html and "No down session" in html


def test_missing_intermediate_close_keeps_only_closing_concentration():
    checks = _checks()
    del checks[C.identity]["closes"][5]
    html = _render(_review(checks))
    assert "68.75%" in html and "22 matching closes" in html
    assert "3 of 4 holdings have 22 matching closes" in html and "4 of 4 have split checks" in html
    assert f"CCC · First missing close {DAYS[5]}" in html
    assert "−$96.00" not in html and "Volatility contribution" not in html
    assert "Current drawdown" not in html and "At the 21-session high" not in html


def test_shared_missing_date_and_legacy_quote_are_separate_risk_gaps():
    checks = _checks()
    for row in checks.values():
        del row["closes"][9]
    del checks[B.identity]["last_split"]
    html = _render(_review(checks))
    assert "0 of 4 holdings have 22 matching closes" in html and "3 of 4 have split checks" in html
    assert "Split check missing · BBB" in html and f"AAA, BBB, CCC, DDD · First missing close {DAYS[9]}" in html
    assert "How risk changed" not in html and "Effective holdings" not in html
    assert "split checks" not in _render(dict(_review(checks), history_unverified=True))


def test_single_holding_short_history_reports_the_first_required_close():
    checks = _checks()
    checks[A.identity]["closes"] = checks[A.identity]["closes"][-5:]
    html = _render(analyze_holdings((A,), checks, today=TODAY, positions_as_of=DAYS[0]))
    assert "Fewer than 22 matching closes · Split check available" in html
    assert f"AAA · First missing close {DAYS[0]}" in html


@pytest.mark.parametrize("field,bad", [
    ("sec_cik", D.sec_cik), ("shares", 8), ("closes", (15,) * 22),
    ("closes", (None,) + (40,) * 21), ("closes", (40,) * 22),
])
def test_history_must_match_the_displayed_positions(field, bad):
    result = _review(_checks())
    result["horizons"]["21"]["holding_paths"]["AAA"][field] = bad
    assert _drivers(result) is None


def test_unverified_or_incompatible_data_never_reweights_remaining_stocks():
    checks = _checks()
    missing_split = _checks()
    del missing_split[A.identity]["last_split"]
    for result in (dict(_review(checks), history_unverified=True),
                   _review(checks, as_of=str(TODAY + timedelta(days=1))),
                   _review(checks | {A.identity: dict(checks[A.identity], price_status="stale")}),
                   _review(missing_split)):
        html = _render(result)
        assert html and "Effective holdings" not in html and "−$" not in html and "68.75%" not in html


def test_historical_provisional_review_keeps_both_qualifiers_and_dates():
    checks = _checks()
    for row in checks.values():
        row.update(price_status="stale", original_price_status="checked", price_success_at=DAYS[-1] + "T23:00:00Z")
    result = analyze_holdings((A, B, C, D), checks, today=TODAY + timedelta(days=9),
                              historical=True, positions_as_of=DAYS[0])
    html = _render(result, confirmed=False)
    profile = PositionProfile((A, B, C, D), DAYS[0], False, (), "private")
    report = printable_review(result, {}, profile).decode()
    section = report.split("<h2>Drawdown and recovery")[1].split("<h2>")[0]
    assert all(s in section for s in ("Historical", "expired closes", "Provisional", DAYS[-1], "+25.00%"))
    assert "Historical" in html and "expired" in html and "Provisional" in html
    assert DAYS[0] in html and DAYS[-1] in html and "−$96.00" in html
