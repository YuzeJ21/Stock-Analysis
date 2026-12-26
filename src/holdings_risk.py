"""Concentration and realized risk on the fixed-share paths used by Performance."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from itertools import pairwise
from math import fsum, isclose, sqrt
from statistics import fmean
from sys import float_info

import pandas as pd

from src import holdings_review as view
from src.holdings_analytics import _pairs, opening_paths
from src.holdings_concentration import leading_weight, stock_exposure, stock_values, stock_weights
from src.review_metrics import TRADING_DAYS


def _values(window):
    return pd.DataFrame({symbol: [close * path["shares"] for close in path["closes"]]
                         for symbol, path in window["holding_paths"].items()})


def _daily_risk(frame):
    """Use each day's opening basket value to preserve offsets and changing weights."""
    basket = frame.sum(axis=1, skipna=False)
    returns = basket.pct_change(fill_method=None).iloc[1:]
    declines = basket / basket.cummax() - 1
    sigma = returns.std(ddof=0)
    contributions = {}
    if sigma > 8 * float_info.epsilon:
        # Cov(component, return) / sigma sums to the basket's daily volatility.
        components = frame.diff().div(basket.shift(), axis=0).iloc[1:]
        covariance = (components - components.mean()).mul(returns - returns.mean(), axis=0).mean()
        contributions = (covariance * 100 / sigma).to_dict()
    return basket, returns, declines, sigma * 100, contributions


def _drivers(result):
    """Attribute basket moves over exactly 21 common intervals, including offsets."""
    window = result["horizons"]["21"]
    paths = window.get("holding_paths", {})
    dates = window.get("dates", ())
    rows = result["positions"]
    if (window["reason"] or len(dates) != 22 or dates[0] != window["start"]
            or dates[-1] != window["end"] or window["end"] != result["as_of"]
            or any(a >= b for a, b in zip(dates, dates[1:])) or len(paths) != len(rows)):
        return None
    for row in rows:
        path = paths.get(row["ticker"])
        if (not path or path["sec_cik"] != row["sec_cik"] or path["shares"] != row["shares"]
                or len(path["closes"]) != len(dates) or path["closes"][-1] != row["close"]
                or any(type(close) not in (float, int) or not 1e-20 <= close <= 1e20 for close in path["closes"])):
            return None
    _, _, declines, sigma, parts = _daily_risk(_values(window))
    annual = sqrt(TRADING_DAYS)
    totals = result["totals"]
    if (totals["volatility_pct"] is None or totals["drawdown_pct"] is None
            or not isclose(sigma * annual, totals["volatility_pct"], abs_tol=1e-10)
            or not isclose(declines.min() * 100, totals["drawdown_pct"], abs_tol=1e-10)):
        return None

    volatility = {symbol: value * annual for symbol, value in parts.items()}
    return volatility, *_worst_losses(dates, list(_stock_path(window).values()))


def _risk_row(label, before, after, unit="%"):
    def number(value, suffix, signed=False):
        if value is not None and abs(value) < .005:
            value = 0.
        return view.pct(value, unit=suffix, signed=signed)

    delta = after - before if before is not None and after is not None else None
    return label, number(before, unit), number(after, unit), number(delta, " pp", True)


def _mix_table(result, opening_window, checks, today, confirmed):
    if not opening_window or not opening_window["changes"]:
        return ""
    opening = opening_window["opening"]
    paths, reason = opening_paths(opening, result, "21", checks, today=today)
    title = "Risk at opening and latest shares"
    html = f"<h4>{title}</h4>"
    if reason:
        return html + f"<small>Comparison unavailable. {view._e(reason)}</small>"
    horizon = result["horizons"]["21"]

    def measures(holdings):
        _, _, loss, volatility, _ = _daily_risk(_values({"holding_paths": holdings}))
        return volatility, loss.min() * 100, loss.iloc[-1] * 100

    latest = horizon["holding_paths"]
    before, after = measures(paths), measures(latest)
    labels = ("Daily volatility", "Max drawdown", "Current drawdown")
    rows = [_risk_row(label, before[i], after[i]) for i, label in enumerate(labels)]
    opening_values = _values_at(paths, -1)
    latest_values = _values_at(latest, -1)
    for count, label, names in ((1, "Largest closing weight", "Largest holding"),
                                (2, "Top two closing weight", "Top two holdings")):
        if min(len(opening_values), len(latest_values)) >= count:
            earlier, left = leading_weight(opening_values, count)
            current, right = leading_weight(latest_values, count)
            rows.append(_risk_row(label, left, right))
            rows.append((names, earlier, current, "—"))

    def heading(name, size):
        return f"{name} · {size} stock{'s' if size != 1 else ''}"

    columns = ("Measure", heading("Opening", len(paths)), heading("Latest", len(result["positions"])), "Change")
    history = "Historical · " if result["historical"] else ""
    estimate = "" if confirmed and opening.confirmed else "Provisional estimates · "
    html += (f'<small>{history}{estimate}Same 21 sessions · {horizon["start"]} to {horizon["end"]}. '
             f'Shares dated {opening.as_of} and {result["positions_as_of"]}.</small>')
    html += '<div class="hp-trend">' + view._table(title, columns, rows) + "</div>"
    return html + ("<small>Each set of shares is held fixed across the same closes and uses its own high. Change is latest minus "
                   "opening in percentage points. This comparison excludes trades and cash flows.</small>")


def _values_at(paths, index):
    return stock_values(dict(ticker=name, shares=p["shares"], close=p["closes"][index])
                        for name, p in paths.items())


def _stock_path(window):
    return {day: _values_at(window["holding_paths"], i) for i, day in enumerate(window["dates"])}


def _worst_losses(dates, values):
    """Compare decimal values as in recovery. A tied high may have a different holding mix."""
    with localcontext() as ctx:
        ctx.prec = 128
        levels = [sum(row.values()) for row in values]
        # Keep the first occurrence of a tied loss, but the last high before it.
        worst = 1
        high = peak = low = 0
        for i in range(1, len(levels)):
            if levels[i] * levels[worst - 1] < levels[worst] * levels[i - 1]:
                worst = i
            if levels[i] >= levels[high]:
                high = i
            elif levels[i] * levels[peak] < levels[low] * levels[high]:
                peak, low = high, i

        def loss(start, end):
            if levels[end] >= levels[start]:
                return None
            changes = {name: value - values[start][name] for name, value in values[end].items()}
            rate = 100 * (levels[end] - levels[start]) / levels[start]
            return dict(dates=(dates[start], dates[end]), pct=float(rate),
                        changes={name: float(delta) for name, delta in changes.items()},
                        contributions={name: 100 * delta / levels[start] for name, delta in changes.items()})

        return loss(worst - 1, worst), loss(peak, low)


def _loss_change(label, before, after, unit):
    def render(value, suffix):
        return _signed_change(value, suffix) if value is not None else "—"

    change = after - before if before is not None and after is not None else None
    return label, render(before, unit), render(after, unit), render(change, " pp")


def _drawdown_rows(earlier, recent):
    def dates(loss):
        return " to ".join(loss["dates"]) if loss else "No decline"

    before, after = ((loss or {}).get("contributions", {}) for loss in (earlier, recent))
    if len(after or before) < 2:
        return []
    rows = [("Peak to trough", dates(earlier), dates(recent), "—")]
    for name in sorted(after or before, key=(after or before).get):
        rows.append(_loss_change(name, before.get(name), after.get(name), " pp"))
    rows.append(_loss_change("Stocks", earlier and earlier["pct"], recent and recent["pct"], "%"))
    return rows


def _loss_rows(values):
    """Use each down day's starting stock value for all contributions, including offsets."""
    def losses(closes):
        moves = []
        parts = dict.fromkeys(closes[0], Decimal(0))
        for left, right in zip(closes, closes[1:]):
            start, end = sum(left.values()), sum(right.values())
            if end >= start:
                continue
            moves.append(100 * (end - start) / start)
            for name in parts:
                parts[name] += 100 * (right[name] - left[name]) / start
        if not moves:
            return 0, None, {}
        count = len(moves)
        return count, sum(moves) / count, {name: value / count for name, value in parts.items()}

    with localcontext() as ctx:
        ctx.prec = 128
        first, earlier, before = losses(values[-21:-10])
        last, recent, after = losses(values[-11:])
        count = f"{last - first:+d}".replace("-", "−") if first != last else "0"
        summary = [("Down sessions", f"{first} of 10", f"{last} of 10", count),
                   _loss_change("Average return on down sessions", earlier, recent, "%")]
        detail = []
        if len(values[0]) > 1 and (first or last):
            names = sorted(after or before, key=(after or before).get)
            detail = [_loss_change(name, before.get(name), after.get(name), " pp") for name in names]
            detail.append(_loss_change("Stocks", earlier, recent, "%"))
        return summary, detail


def _pair_window(paths, values, interval):
    """Keep joint declines even if other stocks more than offset the pair's loss."""
    prices = {ticker: path["closes"][interval] for ticker, path in paths.items()}
    periods = [(a, b, sum(a.values()), sum(b.values())) for a, b in pairwise(values[interval])]
    result = {}
    for pair in _pairs(prices):
        names = pair["left"], pair["right"]
        joint = [(100 * sum(b[n] - a[n] for n in names) / opening, 100 * (closing - opening) / opening)
                 for a, b, opening, closing in periods if all(b[n] < a[n] for n in names)]
        coefficient = pair["correlation"]
        correlation = "—" if coefficient is None else f"{round(coefficient, 2) or 0:.2f}".replace("-", "−")
        if joint:
            count = len(joint)
            contribution = _signed_change(sum(x for x, _ in joint) / count, " pp")
            basket = _signed_change(sum(y for _, y in joint) / count, "%")
        else:
            contribution = basket = "—"
        result[names] = correlation, len(joint), contribution, basket
    return result


def _pair_trends(paths, values):
    if len(paths) < 2:
        return ""
    with localcontext() as ctx:
        ctx.prec = 128
        before = _pair_window(paths, values, slice(-21, -10))
        after = _pair_window(paths, values, slice(-11, None))
        weights = {names: stock_exposure(values[-1], names)[1] for names in after}
    order = sorted(after, key=lambda names: (before[names][1] - after[names][1], -weights[names], names))
    rows = [(" / ".join(names), view.pct(weights[names], signed=False),
             *(f"{a} → {b}" for a, b in zip(before[names], after[names], strict=True))) for names in order]
    columns = ("Pair", "End weight", "Correlation", "Both down out of 10", "Pair contribution", "Portfolio return")
    return ('<details><summary>Which stocks fell together more often?</summary>'
            '<small>Earlier 10 → latest 10. Pairs with the largest increase in shared declines appear first. '
            'Correlation uses all ten daily returns and needs variation in both stocks.</small>'
            '<div class="hp-trend">' + view._table("Pair trends", columns, rows) + '</div>'
            '<small>The final two columns average only sessions when both stocks fell. Pair contribution uses '
            'the full basket’s previous closing value, in percentage points. Portfolio return includes the other '
            'holdings. A dash means no joint decline or an unavailable correlation. Pair weights overlap. '
            'Short windows cannot establish a common cause.</small></details>')


def _trend_table(window):
    """Only called after the 21-session paths reconcile with the displayed positions and totals."""
    dates = window["dates"]
    frame = _values(window)
    # Share just the close that ends the first window and starts the next.
    _, _, _, first_vol, first_parts = _daily_risk(frame.iloc[-21:-10])
    _, _, _, last_vol, last_parts = _daily_risk(frame.iloc[-11:])
    values = list(_stock_path(window).values())
    _, earlier = _worst_losses(dates[-21:-10], values[-21:-10])
    _, recent = _worst_losses(dates[-11:], values[-11:])

    rows = [_risk_row("Daily volatility", first_vol, last_vol),
            _loss_change("Max drawdown", earlier["pct"] if earlier else 0, recent["pct"] if recent else 0, "%")]
    losses, contributions = _loss_rows(values)
    rows.extend(losses)
    show_parts = len(frame.columns) > 1 and bool(first_parts or last_parts)
    if show_parts:
        rows.extend(_risk_row(f"{symbol} contribution", first_parts.get(symbol), last_parts.get(symbol), " pp")
                    for symbol in frame.columns)
    title = "How risk changed"
    dates_label = f"Earlier 10 · {dates[-21]} to {dates[-11]} / Latest 10 · {dates[-11]} to {dates[-1]}"
    html = (f"<h4>{title}</h4><small>{view._e(dates_label)}</small>"
            '<style>.hp-review .hp-trend .hp-scroll td {color:inherit}</style><div class="hp-trend">')
    html += view._table(title, ("Measure", "Earlier 10", "Latest 10", "Change"), rows)
    html += ("</div><small>Each period uses 10 daily returns at fixed shares. Volatility is the standard "
             "deviation of those returns. Drawdown uses only peaks within each period. "
             "Down sessions count declines in total stock value. The average uses only those declines and is "
             "blank (—) when there are none. Change is latest minus earlier in sessions or percentage points (pp).</small>")
    if show_parts:
        html += "<small>Contributions sum to daily volatility before rounding. Negative values offset some volatility."
        if not first_parts or not last_parts:
            html += " A dash in a contribution row means one period had no measurable variation."
        html += "</small>"
    html += _pair_trends(window["holding_paths"], values)
    if declines := _drawdown_rows(earlier, recent):
        html += '<details><summary>Which holdings drove each drawdown?</summary>'
        html += view._table("Contributions to each drawdown",
                            ("Holding", "Earlier 10", "Latest 10", "Change"), declines)
        html += ("<small>Each stock’s change from the portfolio peak to the trough is divided by the "
                 "combined stock value at that peak. Gains offset losses. A change requires a decline "
                 "in both periods.</small></details>")
    if contributions:
        html += '<details><summary>Which holdings drove the average loss?</summary>'
        html += view._table("Contributions on portfolio down days",
                            ("Holding", "Earlier 10", "Latest 10", "Change"), contributions)
        html += ("<small>Each holding’s daily change is divided by the previous close’s total stock value. "
                 "Averages use only days when the portfolio fell. Positive contributions offset losses. "
                 "Each column sums to the average stock return before rounding.</small></details>")
    return html


@dataclass(frozen=True)
class DrawdownReview:
    peak_date: str
    sessions: int
    peak: dict
    end: dict
    high: Decimal
    latest: Decimal
    progress: str
    decline: str
    recovery: str

    def summary(self):
        current = (f"Current drawdown {self.decline} from {self.peak_date} · {self.recovery} to recover"
                   if self.sessions else "At the 21-session high")
        return " · ".join(filter(None, (self.progress, current)))


def _signed_change(value, unit):
    if 0 < abs(value) < Decimal("0.005"):
        return ("down " if value < 0 else "up ") + "<0.005" + unit
    return view.pct(value, unit=unit)


def _recovery_progress(dates, totals, worst):
    if not worst:
        return ""
    start, trough = worst["dates"]
    high, low = totals[start], totals[trough]
    if high <= low:
        return ""
    prefix = f"Worst decline {start} to {trough} · "
    regained = next((d for d in dates if d > trough and totals[d] >= high), None)
    if regained:
        return prefix + f"Regained that high on {regained}"
    fraction = 100 * (totals[dates[-1]] - low) / (high - low)
    if fraction < 0:
        return ""
    label = (">99.99%" if fraction >= Decimal("99.995") else "<0.005%" if 0 < fraction < Decimal("0.005")
             else view.pct(fraction, signed=False))
    return prefix + label + " of the loss recovered"


def drawdown_review(window, worst):
    """The worst decline may have recovered before a new, independent decline."""
    dates = window["dates"]
    with localcontext() as ctx:
        ctx.prec = 128
        values = _stock_path(window)
        totals = {d: sum(v.values()) for d, v in values.items()}
        # Use decimal shares and closes so a tie cannot become a tiny outstanding loss.
        high, day = max((total, d) for d, total in totals.items())
        latest = totals[dates[-1]]
        sessions = len(dates) - 1 - dates.index(day)
        return DrawdownReview(day, sessions, values[day], values[dates[-1]], high, latest,
                              _recovery_progress(dates, totals, worst),
                              _signed_change(100 * (latest - high) / high, "%"),
                              _signed_change(100 * (high - latest) / latest, "%"))


def _active_drawdown(window, worst):
    """Use the most recent joint high. Individual highs on different dates cannot be added."""
    def money(value, signed=False):
        if 0 < abs(value) < Decimal("0.005"):
            return view.exact_usd(value, signed=signed)
        return view.money(value, signed=signed)

    with localcontext() as ctx:
        ctx.prec = 128
        review = drawdown_review(window, worst)
        sessions, high, latest = review.sessions, review.high, review.latest
        progress = f"<small>{view._e(review.progress)}</small>" if review.progress else ""
        if not sessions:
            return progress + f"<small>At the 21-session high · {money(high)} on {view._e(review.peak_date)}.</small>"
        peak, end = review.peak, review.end
        duration = f"{sessions} session{'s' if sessions != 1 else ''} below the high on {review.peak_date}"
        cards = (view._card("Current drawdown", review.decline, duration),
                 view._card("Shortfall", money(high - latest), f"From {money(high)} to {money(latest)}"),
                 view._card("Gain to recover", review.recovery, f"From the {window['end']} close"))

        def row(name, start, finish):
            delta = finish - start
            return (name, money(start), money(finish), money(delta, True), _signed_change(100 * delta / high, " pp"))

        rows = [row(name, peak[name], end[name]) for name in sorted(peak, key=lambda k: end[k] - peak[k])]
        rows.append(row("Stocks", high, latest))
        columns = ("Holding", "At portfolio high", "Latest", "Change · USD", "Contribution")
        html = progress + '<div class="hp-cards">' + "".join(cards) + "</div>"
        html += view._table("Changes from portfolio high", columns, rows)
        return html + ("<small>Each stock’s dollar change is divided by the portfolio high. "
                       "Gains offset losses. Recovery uses the smaller, latest portfolio value.</small>")


def _loss_card(title, loss):
    if not loss:
        return view._card(title, "—", "No down session")
    return view._card(title, _signed_change(loss["pct"], "%"), " to ".join(loss["dates"]))


def _attribution(result, volatility, session, drawdown):
    def change(loss, ticker=None):
        if not loss:
            return "—"
        changes = loss["changes"]
        return view.money(changes[ticker] if ticker else sum(changes.values()), signed=True)

    rows = []
    weights = stock_weights(result)
    for row in sorted(result["positions"], key=lambda row: volatility.get(row["ticker"], 0), reverse=True):
        ticker = row["ticker"]
        rows.append((ticker, view.pct(weights[ticker], signed=False),
                     view.pct(volatility.get(ticker), signed=False, unit=" pp"),
                     change(session, ticker), change(drawdown, ticker)))
    rows.append(("Stocks", "100%", view.pct(result["totals"]["volatility_pct"], signed=False),
                 change(session), change(drawdown)))
    window = result["horizons"]["21"]
    context = (f'21 sessions · {window["start"]} to {window["end"]} · constant shares and USD closes. '
               'Cash, trades, dividends and fees are excluded.')
    html = f"<small>{view._e(context)}</small>"
    html += view._table("Stock risk over 21 sessions",
                        ("Holding", "End weight", "Volatility contribution", "Worst session · USD", "Drawdown · USD"),
                        rows)
    if volatility:
        html += ("<small>Contributions add up to annualized volatility in percentage points (pp). "
                 "They reflect each holding’s daily move, prior weight and co-movement with the stocks combined. "
                 "A negative contribution offset some volatility.</small>")
    else:
        html += ("<small>Combined daily returns had no measurable variation, "
                 "so volatility contributions are unavailable.</small>")
    if drawdown:
        html += ("<small>Dollar changes use the same dates for every holding. The worst session is the largest "
                 "one-session percentage loss. Drawdown runs from a closing high to the deepest decline.</small>")
    return html


@dataclass(frozen=True)
class DownSession:
    day: str
    fund: float
    stocks: float
    contributions: dict[str, float]


def _down_sessions(window, symbol):
    """Use the exact benchmark interval matched in Performance and the verified fixed shares."""
    benchmark = window["benchmarks"][symbol]
    prices = benchmark.get("closes", ())
    dates = window.get("dates", ())
    if (window["reason"] or benchmark["reason"] or len(prices) != 22 or len(prices) != len(dates)
            or any(type(p) not in (int, float) or not 1e-20 <= p <= 1e20 for p in prices)):
        return None
    paths = window["holding_paths"]
    sessions = []
    for i in range(1, len(prices)):
        if prices[i] >= prices[i - 1]:
            continue
        opening = fsum(p["closes"][i - 1] * p["shares"] for p in paths.values())
        parts = {ticker: (p["closes"][i] - p["closes"][i - 1]) * p["shares"] / opening * 100
                 for ticker, p in paths.items()}
        stocks = fsum(parts.values())
        if abs(stocks) < 8 * float_info.epsilon * 100:
            stocks = 0.
        sessions.append(DownSession(dates[i], (prices[i] / prices[i - 1] - 1) * 100, stocks, parts))
    return tuple(sessions)


def _render_down_days(st, window, sources, label):
    funds = {symbol: _down_sessions(window, symbol) for symbol in ("SPY", "QQQ")}
    if all(days is None for days in funds.values()):
        st.caption("To compare down days, refresh SPY or QQQ for the same 22 closes as the stocks.")
        return
    with st.expander("How stocks moved when SPY or QQQ fell"):
        st.caption(f'{label} · {window["start"]} to {window["end"]} · Each row uses just the sessions when that fund fell. '
                   'Averages are arithmetic daily returns at fixed shares. The gap is stocks minus fund in '
                   'percentage points (pp). Cash, trades, dividends and fees are excluded.')
        rows = []
        for symbol, days in funds.items():
            if not days:
                status = "0 of 21" if days is not None else "Need matching closes"
                rows.append((symbol, status, "—", "—", "—", "—"))
                continue
            stocks = fmean(d.stocks for d in days)
            fund = fmean(d.fund for d in days)
            rows.append((symbol, f"{len(days)} of 21", f"{sum(d.stocks < 0 for d in days)} of {len(days)}",
                         view.pct(fund), view.pct(stocks), view.pct(stocks - fund, unit=" pp")))
        headers = ("Fund", "Fund fell", "Stocks also fell", "Avg fund", "Avg stocks", "Avg gap")
        st.html(view._wrap(view._table("Benchmark down days", headers, rows)))
        choices = [symbol for symbol, days in funds.items() if days]
        if choices:
            symbol = st.selectbox("Show days when this fund fell", choices, key="hp-down-fund")
            columns = ("Session", symbol, "Stocks", "Gap", *(f"{t} · pp" for t in window["holding_paths"]))
            detail = [(d.day, view.pct(d.fund), view.pct(d.stocks), view.pct(d.stocks - d.fund, unit=" pp"),
                       *(view.pct(x, unit="") for x in d.contributions.values())) for d in reversed(funds[symbol])]
            st.html(view._wrap(view._table(f"Stocks on {symbol} down days", columns, detail)))
            st.caption("Each holding’s contribution uses the previous close’s stock weight. "
                       "Contributions sum to the stock return before rounding.")
        for line in sources:
            if line.startswith(("SPY", "QQQ")):
                st.caption(line)


def _trend_gap(result):
    """Count the same validated 21-session windows used by Performance, with the full sheet as denominator."""
    rows = result["positions"]
    unknown = result["unknown_splits"]
    missing = [row for row in rows if row["returns_pct"]["21"] is None]
    if not missing and not unknown:
        return "Check that the 21-session price history agrees with the displayed positions and totals."
    count = len(rows)
    if count == 1:
        summary = "22 matching closes" if not missing else "Fewer than 22 matching closes"
        if not unknown:
            summary += " · Split check available"
    else:
        summary = (f"{count - len(missing)} of {count} holdings have 22 matching closes · "
                   f"{count - len(unknown)} of {count} have split checks")
    lines = [f"21-session risk through {result['as_of']} · {summary}."]
    if unknown:
        lines.append("Split check missing · " + ", ".join(unknown) + ".")
    groups = {}
    for row in missing:
        groups.setdefault(row.get("first_missing_close"), []).append(row["ticker"])
    for gap, tickers in groups.items():
        detail = f"First missing close {gap}" if gap else "Check trading dates"
        lines.append(f"{', '.join(tickers)} · {detail}.")
    return " ".join(lines)


def _risk_problem(result):
    if result.get("history_unverified"):
        return "Verify Monitor history to review stock risk."
    if result["reason"] or not result["as_of"]:
        return "Stock risk needs verified USD closes on the same date for every holding."
    if result["unknown_splits"]:
        return _trend_gap(result)
    if result["positions_as_of"] and result["positions_as_of"] > result["as_of"]:
        return "Stock risk needs closing prices on or after the saved position date."
    return ""


def _risk_label(result, confirmed):
    label = "Historical stock risk · expired closes" if result["historical"] else "Stock risk"
    return label if confirmed else label + " · Provisional estimates"


def printable_drawdown(result, profile):
    """Only attach a recovery calculation for the same dated sheet and complete stock paths."""
    if _risk_problem(result) or profile.as_of != result["positions_as_of"]:
        return ""
    shares = {p.identity: p.shares for p in profile.positions}
    if shares != {(r["ticker"], r["sec_cik"]): r["shares"] for r in result["positions"]}:
        return ""
    drivers = _drivers(result)
    if not drivers:
        return ""
    window = result["horizons"]["21"]
    label = _risk_label(result, profile.confirmed)
    note = (f"{label} · {window['start']} to {window['end']} · fixed shares · "
            f"Max drawdown {view.pct(result['totals']['drawdown_pct'])}")
    return ("<h2>Drawdown and recovery · 21 sessions</h2>"
            + view._wrap(f"<small>{view._e(note)}</small>" + _active_drawdown(window, drivers[2])))


def render_holdings_risk(st, result, *, confirmed, sources=(), opening_window=None, checks=None, today=None,
                         benchmarks=None, now=None):
    """Show closing concentration independently of longer-window availability."""
    if problem := _risk_problem(result):
        st.caption(problem)
        return

    rows = sorted(result["positions"], key=lambda row: row["weight_pct"], reverse=True)
    effective = 1 / sum((row["weight_pct"] / 100) ** 2 for row in rows)
    cards = []
    if len(rows) > 1:
        leaders, weight = leading_weight(stock_values(result["positions"]), 2)
        cards.append(view._card("Top two weights", view.pct(weight, signed=False), leaders))
    count = f"Across {len(rows)} stocks" if len(rows) > 1 else "One stock"
    cards.append(view._card("Effective holdings", f"{effective:.2f}", count))
    drivers = _drivers(result)
    if drivers:
        _, session, drawdown = drivers
        cards.extend((_loss_card("Worst session", session), _loss_card("Max drawdown", drawdown)))
    label = _risk_label(result, confirmed)
    html = f'<h4>{view._e(label)} · {view._e(result["as_of"])}</h4>'
    html += '<div class="hp-cards">' + "".join(cards) + "</div>"
    html += ("<small>The effective count is the number of equal weights with the same concentration. "
             "It uses closing stock weights and ignores co-movement.</small>")
    if drivers:
        html += _attribution(result, *drivers)
        html += _active_drawdown(result["horizons"]["21"], drawdown)
        html += _trend_table(result["horizons"]["21"])
        html += _mix_table(result, opening_window, checks, today, confirmed)
    else:
        html += f"<small>{view._e(_trend_gap(result))}</small>"
    st.html(view._wrap(html))
    if drivers:
        _render_down_days(st, result["horizons"]["21"], sources, label)
        if benchmarks is not None and st.checkbox("Show 63-session beta vs SPY and QQQ", key="hp-beta"):
            from src.holdings_beta import render_beta

            render_beta(st, result, checks, benchmarks, now=now, label=label, sources=sources,
                        opening_window=opening_window, confirmed=confirmed)
