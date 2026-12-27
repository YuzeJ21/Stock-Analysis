"""Private, price-only analysis of a fixed share basket over matched Monitor closes."""

from collections.abc import Mapping
from datetime import date, datetime, timezone
from itertools import combinations
from math import isclose, isfinite
from sys import float_info

import pandas as pd

from src.config import AppConfig
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_profile import Position, ambiguous_position_ids
from src.holdings_sessions import observed_close, trailing_sessions
from src.monitor_brief import valid_close_time, verified_quote_url
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.personal_research_list import MAX_TRACKED_ISSUERS
from src.review_metrics import benchmark_relative_return, max_drawdown, rolling_volatility
from src.risk import allowed_position_percent, concentration_risk


_WINDOWS = (1, 5, 21)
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


def _split_problem(status, positions_as_of):
    if pending := _iso_date(status.get("split_review_date")):
        effective = _iso_date(positions_as_of)
        review = " Review shares and cost per share in Setup." if not effective or effective < pending else ""
        return f"A split was disclosed for {pending}. Refresh prices for a verified post-split close.{review}"
    raw = status.get("last_split")
    if raw is None:
        return None
    boundary = _iso_date(raw)
    quote = _iso_date(status.get("close_date"))
    if not boundary or not quote or boundary > quote:
        return "The split date and closing price could not be reconciled. Refresh prices."
    effective = _iso_date(positions_as_of)
    if not effective or effective < boundary:
        return (f"A split was disclosed for {boundary}. Review shares and cost per share in Setup "
                "and confirm a sheet effective on or after the split.")
    return None


def historical_close_day(positions, checks, *, today, positions_as_of=None):
    """Only offer the last common close when time alone expired all originally checked prices."""
    common = None
    effective = _iso_date(positions_as_of)
    for position in positions:
        status = checks.get(position.identity)
        if not isinstance(status, Mapping) or _split_problem(status, positions_as_of):
            return None
        day = _iso_date(status.get("close_date"))
        observed = _utc_timestamp(status.get("price_success_at"))
        if (not observed_close(day, observed, datetime.now(timezone.utc)) or observed.date() > today
                or (common and day != common)
                or (positions_as_of is not None and (not effective or effective > day))
                or not 0 <= (observed.date() - day).days <= CURRENT_MAX_AGE_DAYS
                or (today - day).days <= CURRENT_MAX_AGE_DAYS
                or status.get("price_status") != "stale" or status.get("original_price_status") != "checked"):
            return None
        common = day
    return common


def _checked_prices(position, status, today, *, historical=False, positions_as_of=None, now=None):
    if not isinstance(status, Mapping):
        return None, "No price check for this ticker and SEC issuer."
    if problem := _split_problem(status, positions_as_of):
        return None, problem
    if historical:
        if (status.get("price_status") != "stale" or status.get("original_price_status") != "checked"
                or status.get("close_date") != today.isoformat()):
            return None, "No verified close for this historical review."
    elif status.get("price_status") != "checked":
        return None, "Refresh this company's price. Earlier or deferred checks cannot value a holding."
    try:
        day = date.fromisoformat(status.get("close_date"))
    except (TypeError, ValueError):
        return None, "No valid closing date."
    if not 0 <= (today - day).days <= CURRENT_MAX_AGE_DAYS:
        return None, "The close is outside the allowed date range."
    if not valid_close_time(day, status, today, now=now, historical=historical):
        return None, "Check when the last regular close was observed."
    bars = status.get("closes")
    if not isinstance(bars, (tuple, list)) or not bars:
        return None, "No completed price history for this holding."
    if not verified_quote_url(position, status):
        return None, "The USD price or its source could not be verified."
    prices = _prices(bars, today)
    if prices is None or tuple(bars[-1]) != (status["close_date"], status["close"]):
        return None, "The price history is incomplete or does not match the latest close."
    if status.get("last_split") and prices.index[0] < status["last_split"]:
        return None, "Price history crosses a disclosed split. Refresh prices before comparing periods."
    return prices, None


def checked_session_prices(position, status, positions_as_of, now, *, historical_day=None):
    prices, issue = _checked_prices(position, status, historical_day or now.date(),
                                    historical=historical_day is not None, positions_as_of=positions_as_of, now=now)
    if issue or "last_split" not in status:
        return None, issue or "Refresh prices to check for stock splits."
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


def _window(series, steps):
    """A price omitted by every stock is still a missing session."""
    if series is None or len(series) <= steps:
        return None
    window = series.tail(steps + 1)
    if tuple(window.index) != trailing_sessions(date.fromisoformat(window.index[-1]), steps + 1):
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
    return dict(closes=tuple(window), return_pct=rate * 100, gap_pct=float(gap * 100), gap_usd=float(gap * start),
                volatility_pct=rolling_volatility(window) * 100 if len(window) == 22 else None,
                drawdown_pct=max_drawdown(window) * 100 if len(window) == 22 else None,
                contributions=contributions, reason=None)


def _horizon(rows, windows, benchmarks, reason):
    result = dict(start=None, end=None, return_pct=None, pnl=None, contributions=[], benchmarks={})
    values, basket = {}, None
    if not reason:
        missing = [ticker for ticker, series in windows.items() if series is None]
        if missing:
            reason = "Need consecutive US trading closes for " + ", ".join(missing) + "."
        else:
            values = {row["ticker"]: windows[row["ticker"]] * row["shares"] for row in rows}
            basket = pd.DataFrame(values).sum(axis=1, skipna=False)
            start = float(basket.iloc[0])
            # Keep only the prices that qualified for this interval, independent
            # of later changes to the source lists used by the chart and opening mix.
            result["holding_paths"] = {
                row["ticker"]: dict(sec_cik=row["sec_cik"], shares=row["shares"], closes=tuple(windows[row["ticker"]]))
                for row in rows
            }
            result.update(start=basket.index[0], end=basket.index[-1], dates=tuple(basket.index),
                          return_pct=_returns(basket) * 100,
                          pnl=float(basket.iloc[-1]) - start)
            for ticker, series in values.items():
                pnl = float(series.iloc[-1] - series.iloc[0])
                result["contributions"].append(dict(ticker=ticker, pnl=pnl, contribution_pct=pnl / start * 100))
    result["reason"] = reason
    result["benchmarks"] = {symbol: _benchmark(series, basket, values, reason)
                            for symbol, series in benchmarks.items()}
    return result, basket


def opening_paths(sheet, result, period, checks, *, today):
    """Price the opening sheet over exactly the same sessions as the latest fixed share basket."""
    horizon = result["horizons"][period]
    if not sheet or not sheet.positions or not horizon["start"] or sheet.as_of > horizon["start"]:
        return None, "No opening holdings were recorded by the first close."
    if not result["positions_as_of"] or result["positions_as_of"] > horizon["end"]:
        return None, "The latest quantities are newer than the closing prices."
    if result["unknown_splits"]:
        return None, "Refresh prices to check split dates for the latest holdings."
    latest = {(row["ticker"], row["sec_cik"]) for row in result["positions"]}
    if ambiguous_position_ids(latest | {p.identity for p in sheet.positions}):
        return None, "Check the ticker and SEC issuer across both position dates."
    if result["historical"]:
        today = historical_close_day(sheet.positions, checks, today=today, positions_as_of=sheet.as_of)
        if not today or today.isoformat() != horizon["end"]:
            return None, "The opening holdings lack matching historical evidence."
    paths = {}
    for position in sheet.positions:
        status = checks.get(position.identity)
        prices, reason = _checked_prices(position, status, today, historical=result["historical"],
                                        positions_as_of=sheet.as_of)
        if reason or "last_split" not in status:
            return None, "Verify the opening holdings, prices and split dates in Monitor."
        sample = prices.loc[horizon["start"]:horizon["end"]]
        if tuple(sample.index) != horizon["dates"]:
            return None, "The opening holdings lack matching closes throughout the window."
        path = horizon["holding_paths"].get(position.ticker)
        if path and (path["sec_cik"] != position.sec_cik or path["closes"] != tuple(sample)):
            return None, "The issuer or prices changed since the latest comparison. Refresh the review."
        paths[position.ticker] = dict(sec_cik=position.sec_cik, shares=position.shares, closes=tuple(sample))
    return paths, None


def opening_return(sheet, result, period, checks, *, today):
    paths, reason = opening_paths(sheet, result, period, checks, today=today)
    if reason:
        return None, reason
    opening = sum(p["shares"] * float(p["closes"][0]) for p in paths.values())
    closing = sum(p["shares"] * float(p["closes"][-1]) for p in paths.values())
    return (closing / opening - 1) * 100, None


def analyze_holdings(positions, checks, *, today, benchmarks=None, shock_pct=-20.0, config=None, historical=False,
                     positions_as_of=None):
    """USD amounts, percentage points and decimal correlations, in input order.

    A missing or mismatched close withholds the basket, not other issuers.
    Basis is optional and only used for unrealized P&L. Historical attribution
    assumes constant shares, excludes cash, dividends, fees and transactions,
    and divides each dollar change by the basket's starting market value.
    """
    if type(today) is not date or type(shock_pct) not in (int, float) or not -100 <= shock_pct <= 1e20:
        raise ValueError("Invalid analysis date or price shock.")
    positions = tuple(Position(p.ticker, p.sec_cik, p.shares, p.cost_basis) for p in positions)
    if historical:
        today = historical_close_day(positions, checks, today=today, positions_as_of=positions_as_of)
        if today is None:
            raise ValueError("A historical review needs one originally verified close date.")
    if (len(positions) > MAX_TRACKED_ISSUERS
            or len({p.ticker.replace(".", "-") for p in positions}) != len(positions)
            or len({p.sec_cik for p in positions}) != len(positions)):
        raise ValueError("Use distinct tracked issuers and price symbols.")
    config = config or AppConfig({})
    limit = allowed_position_percent("", None, config)
    threshold = config.get_pct("portfolio_rules", "classify_as_concentration_risk_if_position_pct_above", .2)
    if not (0 < limit <= 1 and 0 < threshold <= 1):
        raise ValueError("Check the configured concentration thresholds.")
    history, rows, unknown_splits = {}, [], []
    for position in positions:
        status = checks.get(position.identity)
        prices, reason = _checked_prices(position, status, today, historical=historical,
                                         positions_as_of=positions_as_of)
        if prices is not None and "last_split" not in status:
            unknown_splits.append(position.ticker)
        if historical and reason:
            raise ValueError("The saved price history could not be verified for this date.")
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
    horizons, correlations = {}, []
    for steps in _WINDOWS:
        windows = {ticker: _window(series, steps) for ticker, series in history.items()}
        for row in rows:
            sample = windows[row["ticker"]]
            if steps == 21 and sample is None and as_of:
                dates = trailing_sessions(date.fromisoformat(as_of), steps + 1)
                saved = history[row["ticker"]].index
                row["first_missing_close"] = next((d for d in dates if d not in saved), None)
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
    return dict(as_of=as_of, historical=historical, reason=reason, positions_as_of=positions_as_of,
                unknown_splits=unknown_splits,
                concentration_pct=min(limit, threshold) * 100, positions=rows,
                totals=totals, horizons=horizons, correlations=correlations)
