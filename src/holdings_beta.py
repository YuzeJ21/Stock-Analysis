"""Portfolio beta and its window and share effects from matched daily USD closes."""
from dataclasses import dataclass
from math import fsum, isclose, isfinite
from sys import float_info

import pandas as pd

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_analytics import _prices, checked_session_prices, historical_close_day
from src.holdings_profile import Position, ambiguous_position_ids
from src.holdings_sessions import matches_dates, trailing_sessions
from src.review_metrics import beta_vs_benchmark


def _fit(values, fund):
    """Each stock's daily dollar change uses the previous close of the entire basket."""
    rates = fund.pct_change(fill_method=None).iloc[1:]
    if rates.std(ddof=0) <= 8 * float_info.epsilon * max(1, abs(rates.mean())):
        return None, "Daily fund returns have too little variation to measure beta."
    basket = values.sum(axis=1, skipna=False)
    beta = beta_vs_benchmark(basket, fund, min_observations=63)
    parts = values.diff().div(basket.shift(), axis=0).iloc[1:]
    slopes = (parts - parts.mean()).mul(rates - rates.mean(), axis=0).mean() / rates.var(ddof=0)
    if (beta is None or not isfinite(beta) or not all(map(isfinite, slopes))
            or not isclose(fsum(slopes), beta, rel_tol=1e-9, abs_tol=1e-10)):
        return None, "The contributions could not be reconciled to portfolio beta."
    return (beta, slopes.to_dict()), None


def matched_risk_paths(result, checks, benchmarks, *, now, count):
    """Extend the displayed 21-session comparison without changing its prices or mix."""
    end = _iso_date(result["as_of"])
    dates = trailing_sessions(end, count)
    if (not dates or result["reason"] or result.get("history_unverified") or result["unknown_splits"]
            or not result["positions_as_of"] or result["positions_as_of"] > dates[-1]):
        return (), {}, {}, ["Check the dated holdings and the US session calendar before comparing risk."]
    positions = [Position(r["ticker"], r["sec_cik"], r["shares"]) for r in result["positions"]]
    as_of = result["positions_as_of"]
    historical = result["historical"]
    if historical and historical_close_day(positions, checks, today=now.date(), positions_as_of=as_of) != end:
        return (), {}, {}, ["The original checks no longer support this historical close."]
    recent = result["horizons"]["21"]
    if recent.get("dates") != dates[-22:]:
        return (), {}, {}, ["The 21-session comparison does not match the US session calendar."]
    paths = {}
    for position in positions:
        symbol = position.ticker
        series, reason = checked_session_prices(position, checks.get(position.identity), as_of, now,
                                                historical_day=end if historical else None)
        if reason:
            return (), {}, {}, [f"{symbol} · {reason}"]
        if not matches_dates(series, dates):
            return (), {}, {}, [f"{symbol} · Need {count} matching post-split closes from {dates[0]} to {dates[-1]}."]
        path = recent["holding_paths"].get(symbol)
        if (not path or path["sec_cik"] != position.sec_cik or path["shares"] != position.shares
                or tuple(series.iloc[-22:]) != path["closes"]):
            return (), {}, {}, [f"{symbol} · The prices or holdings changed. Reopen the risk comparison."]
        paths[symbol] = series.loc[dates[0]:dates[-1]]

    funds, issues = {}, []
    for symbol in ("SPY", "QQQ"):
        prices = _prices(benchmarks.get(symbol, ()), end if historical else now.date())
        if not matches_dates(prices, dates):
            issues.append(f"{symbol} · Need {count} matching closes from {dates[0]} to {dates[-1]}.")
            continue
        window = prices.loc[dates[0]:dates[-1]]
        if tuple(window.iloc[-22:]) != recent["benchmarks"][symbol].get("closes"):
            issues.append(f"{symbol} · The fund closes changed. Reopen the risk comparison.")
            continue
        funds[symbol] = window
    return dates, paths, funds, issues


def measure_beta(result, checks, benchmarks, *, now):
    """Require all 64 closes for the basket. Each fund qualifies independently."""
    dates, paths, funds, issues = matched_risk_paths(result, checks, benchmarks, now=now, count=64)
    fits = {}
    if not funds:
        return dates, fits, issues
    frame = pd.DataFrame({r["ticker"]: paths[r["ticker"]] * r["shares"] for r in result["positions"]})
    for symbol, window in funds.items():
        fit, reason = _fit(frame, window)
        if reason:
            issues.append(f"{symbol} · {reason}")
        else:
            fits[symbol] = fit
    return dates, fits, issues


@dataclass(frozen=True)
class BetaTrend:
    earlier: float | None
    repriced: float
    latest: float
    recorded: bool

    @property
    def window_effect(self):
        return None if self.earlier is None else self.repriced - self.earlier

    @property
    def share_effect(self):
        return self.latest - self.repriced if self.recorded else None

    @property
    def change(self):
        return None if self.earlier is None else self.latest - self.earlier


@dataclass(frozen=True)
class PortfolioTrend(BetaTrend):
    contributions: dict[str, BetaTrend]

    @classmethod
    def from_fits(cls, earlier, repriced, latest, recorded):
        # Only absence from a verified mix is zero. An unavailable fit is unknown for every stock.
        parts = {
            name: BetaTrend(earlier[1].get(name, 0.) if earlier else None, repriced[1].get(name, 0.),
                            latest[1].get(name, 0.), recorded)
            for name in sorted(repriced[1].keys() | latest[1].keys())
        }
        return cls(earlier[0] if earlier else None, repriced[0], latest[0], recorded, parts)


def beta_trends(result, checks, benchmarks, dates, fits, *, opening, confirmed, now):
    """Change the return window first, then the share counts. Keep the latest fits independent."""
    recorded = bool(confirmed and opening and opening.confirmed and opening.positions)
    latest = tuple(Position(r["ticker"], r["sec_cik"], r["shares"]) for r in result["positions"])
    positions = opening.positions if recorded else latest
    as_of = opening.as_of if recorded else result["positions_as_of"]
    if recorded and (as_of > dates[-22] or as_of > result["positions_as_of"]):
        return {}, ["The earlier share counts must be effective by the earlier close."]
    end = _iso_date(dates[-1])
    historical = result["historical"]
    if historical and historical_close_day(positions, checks, today=now.date(), positions_as_of=as_of) != end:
        return {}, ["The earlier holdings lack matching historical price checks."]
    older = trailing_sessions(end, 85)[:64]
    values, issues = {}, []
    disputed = ambiguous_position_ids(p.identity for p in (*positions, *latest))
    for p in positions:
        if p.identity in disputed:
            return {}, [f"{p.ticker} · Check the ticker and SEC issuer across both position dates."]
        prices, reason = checked_session_prices(p, checks.get(p.identity), as_of, now,
                                                historical_day=end if historical else None)
        if reason or prices.index[-1] != dates[-1] or not matches_dates(prices, dates):
            return {}, [f"{p.ticker} · " + (reason or "The earlier holdings need the same 64 recent closes.")]
        if not older or not matches_dates(prices, older):
            issues.append(f"{p.ticker} · The earlier beta needs 85 consecutive US closes.")
        values[p.ticker] = prices * p.shares
    frame = pd.DataFrame(values)
    can_compare = not issues
    trends = {}
    for symbol, current_fit in fits.items():
        fund = _prices(benchmarks[symbol], end if historical else now.date())
        repriced = current_fit
        if recorded:
            repriced, reason = _fit(frame.loc[list(dates)], fund.loc[list(dates)])
            if reason:
                issues.append(f"{symbol} · Earlier shares on recent closes · {reason}")
                continue
        earlier = None
        if can_compare:
            if not matches_dates(fund, older):
                issues.append(f"{symbol} · The earlier beta needs 85 consecutive US closes.")
            else:
                earlier, reason = _fit(frame.loc[list(older)], fund.loc[list(older)])
                if reason:
                    issues.append(f"{symbol} · Earlier beta · {reason}")
        if earlier is not None or recorded:
            trends[symbol] = PortfolioTrend.from_fits(earlier, repriced, current_fit, recorded)
    return trends, issues


def _number(value, signed=False):
    if value is None:
        return "—"
    rounded = value if abs(value) >= 0.0005 else 0.
    return ("+" if signed and rounded > 0 else "") + f"{rounded:.3f}".replace("-", "−")


def _render_trends(st, result, checks, benchmarks, dates, fits, opening, confirmed, now):
    trends, issues = beta_trends(result, checks, benchmarks, dates, fits, opening=opening,
                                 confirmed=confirmed, now=now)
    for issue in issues:
        st.caption(issue)
    if not trends:
        return
    title = "63-session beta trend"
    st.markdown(f"**{title}**")
    if any(t.earlier is not None for t in trends.values()):
        st.caption(f"Windows ending {dates[-22]} and {dates[-1]} share 42 daily returns. "
                   "The window effect holds shares fixed as the sample moves forward 21 sessions.")
    if any(t.recorded for t in trends.values()):
        st.caption(f"Shares dated {opening.as_of} and {result['positions_as_of']}. The share effect replaces "
                   "the earlier quantities with the latest on the same recent 63 sessions. "
                   "Effects add to the change in beta before rounding.")
    else:
        st.caption("Displayed shares held fixed in both windows. Two confirmed position dates are needed "
                   "to isolate a change in shares.")
    def row(name, t):
        return (name, _number(t.earlier), _number(t.window_effect, True), _number(t.share_effect, True),
                _number(t.latest), _number(t.change, True))

    columns = ("Earlier", "Window effect", "Share effect", "Latest", "Net change")
    rows = [row(symbol, trend) for symbol, trend in trends.items()]
    st.html(view._wrap(view._table(title, ("Fund", *columns), rows)))
    symbol = st.selectbox("Beta changes by holding", list(trends), index=None, placeholder="Choose a fund",
                          key="hp-beta-contributions")
    if symbol not in trends:
        return
    trend = trends[symbol]
    prior = {p.ticker for p in opening.positions} if trend.recorded else set(trend.contributions)
    latest = {r["ticker"] for r in result["positions"]}
    rows = []
    for ticker, part in trend.contributions.items():
        status = " · Latest only" if ticker not in prior else " · Earlier only" if ticker not in latest else ""
        rows.append(row(ticker + status, part))
    rows.append(row("Portfolio", trend))
    title = f"Change in beta contributions vs {symbol}"
    st.html(view._wrap(view._table(title, ("Holding", *columns), rows)))
    st.caption("Each column adds to the portfolio figure before rounding. Changing one position can change "
               "the weights of all the others. A dash means there is no verified comparison.")


def render_beta(st, result, checks, benchmarks, *, now, label, sources, opening_window=None, confirmed=False):
    dates, fits, issues = measure_beta(result, checks, benchmarks, now=now)
    for issue in issues:
        st.caption(issue)
    if not fits:
        return
    st.caption(f"{label} · {dates[0]} to {dates[-1]} · Shares dated {result['positions_as_of']} held fixed "
               "throughout. USD closing prices exclude cash, trades, fees and dividends.")

    rows = [("Portfolio beta", *(_number(beta) for beta, _ in fits.values()))]
    for row in result["positions"]:
        ticker = row["ticker"]
        rows.append((f"{ticker} contribution", *(_number(parts[ticker]) for _, parts in fits.values())))
    st.html(view._wrap(view._table("Beta contributions over 63 sessions", ("Measure", *fits), rows)))
    st.caption("Beta measures how daily stock portfolio returns moved with each fund over these 63 sessions. "
               "A beta of 1.2 means a one percentage point difference in daily fund return corresponded to "
               "a 1.2 point difference in portfolio return on average. Each stock’s contribution uses its prior "
               "closing weight. Contributions add to beta before rounding. A short sample can change quickly.")
    opening = opening_window["opening"] if opening_window else None
    _render_trends(st, result, checks, benchmarks, dates, fits, opening, confirmed, now)
    for source in sources:
        if source.startswith(("SPY", "QQQ")):
            st.caption(source)
