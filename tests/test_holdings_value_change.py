"""Separate observed market changes from quantity differences without assuming transaction times."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from src.holdings_analytics import analyze_holdings, opening_return
from src.holdings_profile import Position, PositionSnapshot, load_position_profile, save_positions
from src.holdings_value_change import compare_values
from test_holdings_analytics import A, B, TODAY, DAYS, _check, _prices
from test_holdings_review_ui import _DAYS, _open, _section, portfolio  # noqa: F401


def _sheet(*positions, day=DAYS[0]):
    return PositionSnapshot(positions, day, True)


def test_price_and_share_change_reconcile_even_when_effects_have_opposite_signs():
    before = _sheet(A, B)
    after = _sheet(replace(A, shares=2.1), replace(B, shares=4), day=DAYS[-1])
    result = compare_values(before, after, _prices(), today=TODAY)
    assert result["totals"] == dict(earlier=500, later=432, price_change=25, quantity_change=-93, difference=-68)
    assert result["rows"][0]["quantity_change"] == Decimal("-48")
    assert all(r["difference"] == r["price_change"] + r["quantity_change"] for r in result["rows"])


def test_entry_exit_and_weekend_are_explicit_and_zeros_have_a_distinct_meaning():
    earlier = _sheet(A, day="2026-08-16")
    report = compare_values(earlier, _sheet(B, day=DAYS[-1]), _prices(), today=TODAY)
    assert report["start"] == "2026-08-14" and report["end"] == DAYS[-1]
    removed, added = report["rows"]
    assert added["start_price"] is None and added["price_change"] == 0 and added["quantity_change"] == 225
    assert removed["later"] == 0 and removed["quantity_change"] == -300
    assert report["totals"]["difference"] == 225 - removed["earlier"]


@pytest.mark.parametrize("issue", ["identity", "missing", "expired", "deferred"])
def test_bad_history_holds_aggregate_but_not_unaffected_issuer(issue):
    checks = _prices()
    if issue == "identity":
        checks[A.ticker, "0000000999"] = checks.pop(A.identity)
    elif issue == "missing":
        checks[A.identity]["closes"] = checks[A.identity]["closes"][1:]
    else:
        checks[A.identity]["price_status"] = "stale" if issue == "expired" else "not_attempted"
    report = compare_values(_sheet(A, B), _sheet(A, B, day=DAYS[-1]), checks, today=TODAY)
    assert report["missing"][0][0] == A.identity and report["totals"] is None
    assert [r["identity"] for r in report["rows"]] == [B.identity]


@pytest.mark.parametrize("sheet_day", ["2026-07-03", "2026-07-04", "2026-07-05"])
def test_a_closed_friday_and_following_weekend_use_thursday_only_for_stock_values(sheet_day):
    from src.holdings_cash_flows import cash_period

    quotes = [("2026-07-01", 90), ("2026-07-02", 100), ("2026-07-06", 110)]
    checks = {A.identity: dict(_check(A, quotes), last_split=None)}
    today = date(2026, 7, 6)
    closed = _sheet(A, day=sheet_day)
    monday = _sheet(A, day=str(today))
    earlier = compare_values(closed, monday, checks, today=today)
    assert earlier["start"] == "2026-07-02" and earlier["totals"]["price_change"] == 25
    later = compare_values(_sheet(A, day="2026-07-01"), closed, checks, today=today)
    assert later["end"] == "2026-07-02" and later["totals"]["price_change"] == 25
    with pytest.raises(ValueError, match="trading days"):
        cash_period(closed, monday, checks, today=today)
    quotes.pop(1)
    assert compare_values(closed, monday, checks, today=today)["totals"] is None


def test_a_holiday_fallback_never_uses_an_unsupported_calendar_or_crosses_a_split():
    quotes = [("2024-12-31", 100), ("2025-01-02", 110)]
    checks = {A.identity: dict(_check(A, quotes), last_split=None)}
    first, last = _sheet(A, day="2025-01-01"), _sheet(A, day="2025-01-02")
    end = date(2025, 1, 2)
    report = compare_values(first, last, checks, today=end)
    assert report["totals"] is None and "calendar" in report["missing"][0][1]
    quotes[:] = [("2026-11-25", 80), ("2026-11-27", 40)]
    checks = {A.identity: dict(_check(A, quotes), last_split="2026-11-27")}
    report = compare_values(_sheet(A, day="2026-11-26"), _sheet(A, day="2026-11-27"),
                            checks, today=date(2026, 11, 27))
    assert report["totals"] is None and "split" in report["missing"][0][1]


def test_future_and_reversed_sheets_fail_closed():
    with pytest.raises(ValueError):
        compare_values(_sheet(A, day=DAYS[-1]), _sheet(A), _prices(), today=TODAY)
    with pytest.raises(ValueError):
        compare_values(_sheet(A), _sheet(A, day=DAYS[-1]), _prices(), today=TODAY - timedelta(days=1))


def test_history_compares_the_selected_versions_in_monitor(tmp_path, portfolio):  # noqa: F811
    tracked, _ = portfolio
    scope = dict(profile_key="local", tracked=tracked, project_root=tmp_path)
    original = load_position_profile(**scope).positions
    save_positions(**scope, positions=original, as_of=_DAYS[-6])
    save_positions(**scope, positions=(replace(original[0], shares=2), *original[1:]), as_of=_DAYS[-1])
    app = _open(tmp_path)
    assert any("Saved quantities changed" in w.value for w in app.warning)
    _section(app, "Setup")
    assert any("Prices +$50.00" in t.value and "Quantities +$121.00" in t.value for t in app.text)
    assert any("Total change +$171.00" in t.value for t in app.text)
    earlier = next(s for s in app.selectbox if s.label == "Earlier save")
    earlier.select(0).run()
    assert not app.exception and any("Total change withheld" in w.value for w in app.warning)
    assert not any("Total change +$171.00" in t.value for t in app.text)


def test_history_discloses_both_the_holiday_and_the_close_used(tmp_path, portfolio):  # noqa: F811
    scope = dict(profile_key="local", tracked=portfolio[0], project_root=tmp_path)
    positions = load_position_profile(**scope).positions
    save_positions(**scope, positions=positions, as_of="2026-11-26")
    save_positions(**scope, positions=positions, as_of="2026-11-27")
    app = _open(tmp_path)
    _section(app, "Setup")
    assert any("closed on 2026-11-26" in c.value and "2026-11-25 close" in c.value for c in app.caption)
    assert any("Total change +$10.00" in t.value for t in app.text)


def _dated_prices():
    return {key: dict(status, last_split=None) for key, status in _prices().items()}


def test_opening_mix_uses_its_own_dollar_weights_over_the_same_closes():
    checks = _dated_prices()
    result = analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[-2])
    earlier = _sheet(replace(A, shares=5), B)
    opening, reason = opening_return(earlier, result, "21", checks, today=TODAY)
    assert reason is None and opening == pytest.approx(10)
    latest = result["horizons"]["21"]["return_pct"]
    assert latest - opening == pytest.approx(-5)
    assert opening_return(_sheet(B), result, "21", checks, today=TODAY)[0] == pytest.approx(-10)
    assert opening_return(_sheet(A, B), result, "21", checks, today=TODAY)[0] == pytest.approx(latest)


@pytest.mark.parametrize("fault", ["missing", "reused", "split", "gap", "legacy", "unknown", "empty", "late", "newer"])
def test_unsupported_opening_mix_never_uses_a_partial_basket(fault):
    checks = _dated_prices()
    earlier = _sheet(A, B)
    if fault == "missing":
        del checks[A.identity]
    elif fault == "reused":
        earlier = _sheet(Position(A.ticker, "0000009999", 5), B)
    elif fault == "split":
        checks[A.identity]["last_split"] = DAYS[1]
    elif fault == "gap":
        del checks[A.identity]["closes"][5]
    elif fault == "legacy":
        checks[A.identity].pop("last_split")
    elif fault == "unknown":
        checks[B.identity].pop("last_split")
    elif fault == "empty":
        earlier = _sheet()
    elif fault == "late":
        earlier = _sheet(A, day=DAYS[2])
    as_of = (TODAY + timedelta(days=1)).isoformat() if fault == "newer" else DAYS[-2]
    result = analyze_holdings((B,), checks, today=TODAY, positions_as_of=as_of)
    value, reason = opening_return(earlier, result, "21", checks, today=TODAY)
    assert value is None and reason and result["horizons"]["21"]["return_pct"] == pytest.approx(-10)


def test_historical_opening_mix_requires_an_originally_checked_close_for_removed_holding():
    from test_holdings_replay import LATER, _expire

    checks = _expire(_dated_prices())
    result = analyze_holdings((B,), checks, today=LATER, historical=True, positions_as_of=DAYS[-1])
    value, reason = opening_return(_sheet(A, B), result, "21", checks, today=LATER)
    assert value == pytest.approx(5) and not reason
    checks[A.identity]["original_price_status"] = "unavailable"
    value, reason = opening_return(_sheet(A, B), result, "21", checks, today=LATER)
    assert value is None and "historical evidence" in reason


def test_printed_comparison_keeps_the_same_gap_and_excludes_previous_balances():
    from src.holdings_profile import PositionProfile, position_windows
    from src.holdings_review_ui import printable_review

    checks = _dated_prices()
    result = analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[-2])
    early = _sheet(replace(A, shares=5, cost_basis=9876543), B)
    latest = _sheet(A, B, day=DAYS[-2])
    profile = PositionProfile((A, B), latest.as_of, True, (), "private", (early, latest))
    windows = position_windows(profile.history, result["horizons"])
    windows["21"]["comparison"] = opening_return(early, result, "21", checks, today=TODAY)
    windows["5"]["comparison"] = (None, "Check the opening price <source>")
    html = printable_review(result, {}, profile, windows=windows).decode()
    assert "+10.00%" in html and "+5.00%" in html and "−5.00 pp" in html
    assert "5 sessions · Check the opening price &lt;source&gt;" in html
    assert "9876543" not in html and "9,876,543" not in html
