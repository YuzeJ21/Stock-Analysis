"""Normalized Monitor price paths use the exact date and identity of their table."""

from datetime import date, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_analytics import analyze_holdings
from src.holdings_chart import render_price_path
from src.holdings_profile import Position
from src.holdings_review import pct
from src.online_company_prices import price_source_url


def _example():
    today = date(2026, 8, 18)
    days = [str(today - timedelta(days=n)) for n in range(33, -1, -1)
            if (today - timedelta(days=n)).weekday() < 5]
    positions = (Position("AAA", "0000000001", 2, 9), Position("BBB", "0000000002", 1, 21))
    checks = {}
    for position, base in zip(positions, (10, 60)):
        bars = tuple((day, base + i) for i, day in enumerate(days))
        checks[position.identity] = dict(price_status="checked", price_url=price_source_url(position.ticker),
                                         close_date=days[-1], close=bars[-1][1], closes=bars, currency="USD")
    funds = {"SPY": [(d, 130 - i) for i, d in enumerate(days)],
             "QQQ": [(d, 125 + i) for i, d in enumerate(days)]}
    report = analyze_holdings(positions, checks, today=today, benchmarks=funds)
    return report, checks, funds


class _Screen:
    frame = None

    def multiselect(self, label, options, **kwargs):
        assert list(options) == ["AAA", "BBB"]
        return ["BBB"]

    def line_chart(self, data, **settings):
        self.frame = data.set_index(settings["x"])
        assert len(self.frame.columns) == len(settings["color"])

    def caption(self, text):
        assert "%" in text


def test_after_midnight_check_can_still_chart_the_prior_close_but_not_a_premature_price():
    report, checks, funds = _example()
    check = next(iter(checks.values()))
    check["price_success_at"] = "2026-08-19T00:30:00Z"
    assert render_price_path(_Screen(), report, checks, funds, window="5")
    check["price_success_at"] = "2026-08-18T19:59:59Z"
    assert not render_price_path(_Screen(), report, checks, funds, window="5")


@pytest.mark.parametrize("window", ["5", "21"])
def test_price_path_is_share_weighted_and_uses_exact_closes_for_each_window(window):
    screen = _Screen()
    report, checks, funds = _example()
    assert render_price_path(screen, report, checks, funds, window=window)
    frame = screen.frame
    assert list(frame.columns) == ["Portfolio", "QQQ", "SPY", "BBB"]
    assert len(frame) == int(window) + 1 and frame.iloc[0].eq(0).all()
    period = report["horizons"][window]
    assert frame.index.strftime("%Y-%m-%d").tolist() == [d for d, _ in funds["SPY"]][-int(window)-1:]
    assert frame["Portfolio"].iloc[-1] == round(period["return_pct"], 2)
    start = len(funds["SPY"]) - len(frame)
    assert frame["Portfolio"].iloc[1] == round(100 * 3 / (80 + start * 3), 2)
    assert frame["BBB"].iloc[-1] == round(report["positions"][1]["returns_pct"][window], 2)
    for ticker in ("SPY", "QQQ"):
        assert frame[ticker].iloc[-1] == round(period["benchmarks"][ticker]["return_pct"], 2)


@pytest.mark.parametrize("change", ["removed", "stale", "gap", "new_price", "held", "different_date", "one"])
def test_unavailable_or_changed_prices_never_show_a_partial_portfolio(change):
    report, checks, funds = _example()
    screen = _Screen()
    key = next(iter(checks))
    first = checks[key]
    if change == "removed":
        checks["AAA", "0000000003"] = checks.pop(key)
    elif change == "stale":
        first["price_status"] = "unavailable"
    elif change == "gap":
        first["closes"] = first["closes"][:-5] + first["closes"][-4:]
    elif change == "new_price":
        first["close"] = 101
        first["closes"] = first["closes"][:-1] + ((first["close_date"], 101),)
    elif change == "held":
        report["horizons"]["21"]["reason"] = "Held"
    elif change == "different_date":
        report["horizons"]["21"]["start"] = "2026-01-01"
    assert not render_price_path(screen, report, checks, funds, window="1" if change == "one" else "21")
    assert screen.frame is None


@pytest.mark.parametrize("change", ["mid_price", "shared_date", "scaled_shares"])
def test_matching_endpoints_do_not_validate_a_changed_portfolio_path(change):
    report, checks, funds = _example()
    if change == "mid_price":
        first = next(iter(checks.values()))
        bars = first["closes"]
        first["closes"] = bars[:-3] + ((bars[-3][0], 1000),) + bars[-2:]
    elif change == "shared_date":
        for status in checks.values():
            bars = status["closes"]
            status["closes"] = bars[:-3] + (("2026-08-15", bars[-3][1]),) + bars[-2:]
    else:
        for row in report["positions"]:
            row["shares"] *= 2
    screen = _Screen()
    assert not render_price_path(screen, report, checks, funds, window="5")
    assert screen.frame is None


def test_changed_prices_before_a_shorter_window_do_not_hide_it():
    report, checks, funds = _example()
    first = next(iter(checks.values()))
    bars = first["closes"]
    first["closes"] = bars[:-7] + ((bars[-7][0], 1000),) + bars[-6:]
    assert render_price_path(_Screen(), report, checks, funds, window="5")
    assert not render_price_path(_Screen(), report, checks, funds, window="21")


@pytest.mark.parametrize("change", ["gap", "held", "missing", "changed_return", "mid_price", "scaled"])
def test_held_benchmark_does_not_prevent_other_supported_series(change):
    report, checks, funds = _example()
    if change == "gap":
        del funds["SPY"][-4]
    elif change == "held":
        report["horizons"]["21"]["benchmarks"]["SPY"]["reason"] = "Held"
    elif change == "missing":
        del funds["SPY"]
    elif change == "changed_return":
        funds["SPY"][-1] = (funds["SPY"][-1][0], 175)
    elif change == "mid_price":
        funds["SPY"][-3] = (funds["SPY"][-3][0], 1000)
    elif change == "scaled":
        funds["SPY"] = [(day, price * 2) for day, price in funds["SPY"]]
    screen = _Screen()
    assert render_price_path(screen, report, checks, funds)
    assert list(screen.frame.columns) == ["Portfolio", "QQQ", "BBB"]


def test_chart_and_performance_table_round_percentage_ties_the_same_way():
    _, checks, funds = _example()
    positions = [Position(ticker, cik, 1) for ticker, cik in checks]
    bars = [(day, 40) for day, _ in funds["SPY"][:-1]] + [("2026-08-18", 41.33)]
    for status in checks.values():
        status.update(closes=bars, close=41.33)
    funds["SPY"] = bars
    report = analyze_holdings(positions, checks, today=date(2026, 8, 18), benchmarks=funds)
    screen = _Screen()
    assert render_price_path(screen, report, checks, funds, window="5")
    expected = pct(report["horizons"]["5"]["return_pct"])
    assert expected == "+3.33%"
    assert all(pct(screen.frame[line].iloc[-1]) == expected for line in ("Portfolio", "SPY", "BBB"))


def test_fresher_fund_closes_do_not_extend_the_selected_window():
    report, checks, funds = _example()
    funds["QQQ"].append(("2026-08-19", 123))
    screen = _Screen()
    assert render_price_path(screen, report, checks, funds)
    assert "QQQ" in screen.frame
    assert str(screen.frame.index[-1].date()) == report["as_of"]


def _chart_app():
    import streamlit as st
    from src.holdings_chart import render_price_path

    render_price_path(st, *st.session_state["analysis"])


def test_portfolio_only_and_optional_companies_render_in_streamlit():
    report, checks, _ = _example()
    app = AppTest.from_function(_chart_app, default_timeout=20)
    app.session_state["analysis"] = (report, checks, {})
    app.run()
    assert not app.exception and len(app.multiselect) == 1
    app.multiselect[0].select("BBB").run()
    assert not app.exception and app.multiselect[0].value == ["BBB"]
