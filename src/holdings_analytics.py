"""Private, price-only analysis of a fixed share basket over matched Monitor closes."""

from collections.abc import Mapping
from datetime import date
from itertools import combinations
from math import isclose, isfinite
from sys import float_info

import pandas as pd

from src.config import AppConfig
from src.holdings_profile import Position
from src.monitor_brief import price_review
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.personal_research_list import MAX_TRACKED_ISSUERS
from src.review_metrics import benchmark_relative_return, max_drawdown, rolling_volatility
from src.risk import allowed_position_percent, concentration_risk


# Use the same elapsed-day limits as Monitor. These are observed bars, not
# calendar estimates, and a missing bar is never filled from another date.
_WINDOWS = {1: 5, 5: 11, 21: 40}
_BENCHMARKS = ("SPY", "QQQ")


def _prices(bars, today):
    """Keep chronological order and reject duplicates before any alignment."""
    prices = {}
    previous = None
    try:
        for stamp, close in bars:
            day = date.fromisoformat(stamp)
            if (day.isoformat() != stamp or day > today or (previous and day <= previous)
                    or type(close) not in (float, int) or not 1e-20 <= close <= 1e20):
                return None
            # Remove floating-point noise around a cent without erasing sub-cent quotes.
            cents = round(close, 2)
            prices[stamp] = cents if isclose(close, cents, rel_tol=1e-7) else close
            previous = day
    except (TypeError, ValueError):
        return None
    return pd.Series(prices, dtype=float) if prices else None


def _checked_prices(position, status, today):
    if not isinstance(status, Mapping):
        return None, "No price check for this ticker and SEC issuer."
    if status.get("price_status") != "checked":
        return None, "Refresh this company's price. Earlier or deferred checks cannot value a holding."
    try:
        day = date.fromisoformat(status.get("close_date"))
    except (TypeError, ValueError):
        return None, "No valid closing date."
    if not 0 <= (today - day).days <= CURRENT_MAX_AGE_DAYS:
        return None, "The close is outside the allowed date range."
    bars = status.get("closes")
    if not isinstance(bars, (tuple, list)) or not bars:
        return None, "No completed price history for this holding."
    # price_review validates the exact provider URL, USD, ticker and quote.
    if status.get("price_source", "Yahoo") != "Yahoo" or not price_review(position, status, today).source:
        return None, "The USD price or its source could not be verified."
    prices = _prices(bars, today)
    if prices is None or tuple(bars[-1]) != (status["close_date"], status["close"]):
        return None, "The price history is incomplete or does not match the latest close."
    return prices, None


def _position(position, prices, reason, shock):
    shares, basis = position.shares, position.cost_basis
    cost = None if basis is None else shares * basis
    row = dict(ticker=position.ticker, sec_cik=position.sec_cik, shares=shares, cost_basis=basis,
               close=None, date=None, value=None, cost=cost, pnl=None, pnl_pct=None,
               weight_pct=None, concentrated=None, returns_pct={str(n): None for n in _WINDOWS},
               volatility_pct=None, drawdown_pct=None, shock_pnl=None, impact_pct=None, reason=reason)
    if prices is not None:
        close = float(prices.iloc[-1])
        value = shares * close
        row.update(close=close, date=prices.index[-1], value=value, shock_pnl=value * shock)
        if cost is not None:
            row.update(pnl=value - cost, pnl_pct=(value - cost) / cost * 100 if cost else None)
    return row


def _window(series, dates, steps):
    if series is None or len(series) <= steps:
        return None
    window = series.tail(steps + 1)
    start, end = window.index[0], window.index[-1]
    if (date.fromisoformat(end) - date.fromisoformat(start)).days > _WINDOWS[steps]:
        return None
    # A peer with a bar inside a gap invalidates this company's period.
    if list(window.index) != [d for d in dates if start <= d <= end]:
        return None
    return window


def _returns(window):
    return float(window.iloc[-1] / window.iloc[0] - 1)


def _pairs(columns):
    returns = pd.DataFrame(columns).pct_change(fill_method=None).iloc[1:]
    results = []
    for left, right in combinations(columns, 2):
        x, y = returns[left], returns[right]
        coefficient = None
        if min(x.max() - x.min(), y.max() - y.min()) > 8 * float_info.epsilon:
            value = x.corr(y)
            if isfinite(value):
                coefficient = float(value)
        results.append(dict(left=left, right=right, correlation=coefficient,
                            down_together=int(((x < 0) & (y < 0)).sum())))
    return results


def _benchmark(prices, basket, values, reason):
    empty = dict(return_pct=None, gap_pct=None, gap_usd=None, contributions=[],
                 volatility_pct=None, drawdown_pct=None)
    if reason or prices is None:
        return dict(empty, reason=reason or "No verified benchmark closes for this period.")
    # Compare the same interval even if the benchmark has a longer history.
    window = prices.loc[basket.index[0]:basket.index[-1]]
    if not window.index.equals(basket.index):
        return dict(empty, reason="Benchmark and holding dates do not match throughout this period.")
    gap = benchmark_relative_return(basket, window)
    rate = _returns(window)
    start = float(basket.iloc[0])
    contributions = []
    for ticker, series in values.items():
        gap_usd = float(series.iloc[-1] - series.iloc[0] * (1 + rate))
        contributions.append(dict(ticker=ticker, gap_usd=gap_usd, gap_pct=gap_usd / start * 100))
    return dict(return_pct=rate * 100, gap_pct=float(gap * 100), gap_usd=float(gap * start),
                volatility_pct=rolling_volatility(window) * 100 if len(window) == 22 else None,
                drawdown_pct=max_drawdown(window) * 100 if len(window) == 22 else None,
                contributions=contributions, reason=None)


def _horizon(rows, windows, benchmarks, reason):
    result = dict(start=None, end=None, return_pct=None, pnl=None, contributions=[], benchmarks={})
    values, basket = {}, None
    if not reason:
        missing = [ticker for ticker, series in windows.items() if series is None]
        if missing:
            reason = "Too few matching closes for " + ", ".join(missing) + "."
        else:
            values = {row["ticker"]: windows[row["ticker"]] * row["shares"] for row in rows}
            basket = pd.DataFrame(values).sum(axis=1, skipna=False)
            start = float(basket.iloc[0])
            result.update(start=basket.index[0], end=basket.index[-1], return_pct=_returns(basket) * 100,
                          pnl=float(basket.iloc[-1]) - start)
            for ticker, series in values.items():
                pnl = float(series.iloc[-1] - series.iloc[0])
                result["contributions"].append(dict(ticker=ticker, pnl=pnl, contribution_pct=pnl / start * 100))
    result["reason"] = reason
    result["benchmarks"] = {symbol: _benchmark(series, basket, values, reason)
                            for symbol, series in benchmarks.items()}
    return result, basket


def analyze_holdings(positions, checks, *, today, benchmarks=None, shock_pct=-20.0, config=None):
    """USD amounts, percentage points and decimal correlations, in input order.

    A missing or mismatched close withholds the basket, not other issuers.
    Basis is optional and only used for unrealized P&L. Historical attribution
    assumes constant shares, excludes cash, dividends, fees and transactions,
    and divides each dollar change by the basket's starting market value.
    """
    if type(today) is not date or type(shock_pct) not in (int, float) or not -100 <= shock_pct <= 1e20:
        raise ValueError("Invalid analysis date or price shock.")
    positions = tuple(Position(p.ticker, p.sec_cik, p.shares, p.cost_basis) for p in positions)
    if (len(positions) > MAX_TRACKED_ISSUERS
            or len({p.ticker.replace(".", "-") for p in positions}) != len(positions)
            or len({p.sec_cik for p in positions}) != len(positions)):
        raise ValueError("Use distinct tracked issuers and price symbols.")
    config = config or AppConfig({})
    limit = allowed_position_percent("", None, config)
    threshold = config.get_pct("portfolio_rules", "classify_as_concentration_risk_if_position_pct_above", .2)
    if not (0 < limit <= 1 and 0 < threshold <= 1):
        raise ValueError("Check the configured concentration thresholds.")
    history, rows = {}, []
    for position in positions:
        prices, reason = _checked_prices(position, checks.get(position.identity), today)
        history[position.ticker] = prices
        rows.append(_position(position, prices, reason, shock_pct / 100))
    reason, as_of = None, None
    if not rows:
        reason = "Enter shares for a tracked company to review holdings."
    elif any(row["reason"] for row in rows):
        reason = "Every holding needs a verified current USD close before basket totals are available."
    elif len({row["date"] for row in rows}) != 1:
        reason = "The holdings have different closing dates. Refresh them together."
    totals = dict(value=None, cost=None, pnl=None, pnl_pct=None, volatility_pct=None, drawdown_pct=None,
                  shock_pnl=None, shock_pct=shock_pct)
    if not reason:
        as_of = rows[0]["date"]
        total = sum(row["value"] for row in rows)
        totals.update(value=total, shock_pnl=total * shock_pct / 100)
        if all(row["cost"] is not None for row in rows):
            cost = sum(row["cost"] for row in rows)
            totals.update(cost=cost, pnl=total - cost, pnl_pct=(total - cost) / cost * 100 if cost else None)
        for row in rows:
            weight = row["value"] / total
            flagged, _ = concentration_risk(weight, limit, threshold)
            row.update(weight_pct=weight * 100, impact_pct=weight * shock_pct, concentrated=flagged)
    references = {symbol: _prices((benchmarks or {}).get(symbol, ()), today) for symbol in _BENCHMARKS}
    dates = sorted({d for prices in history.values() if prices is not None for d in prices.index})
    horizons, correlations = {}, []
    for steps in _WINDOWS:
        windows = {ticker: _window(series, dates, steps) for ticker, series in history.items()}
        for row in rows:
            sample = windows[row["ticker"]]
            if sample is not None:
                row["returns_pct"][str(steps)] = _returns(sample) * 100
                if steps == 21:
                    row["volatility_pct"] = rolling_volatility(sample) * 100
                    row["drawdown_pct"] = max_drawdown(sample) * 100
        horizons[str(steps)], basket = _horizon(rows, windows, references, reason)
        if steps == 21 and basket is not None:
            totals["volatility_pct"] = rolling_volatility(basket) * 100
            totals["drawdown_pct"] = max_drawdown(basket) * 100
            correlations = _pairs(windows)
    return dict(as_of=as_of, reason=reason, concentration_pct=min(limit, threshold) * 100, positions=rows,
                totals=totals, horizons=horizons, correlations=correlations)
