"""Fixed-share shortfalls against a per-stock fit estimated before the evaluation window."""
from dataclasses import dataclass
from itertools import combinations, pairwise
from math import fsum, isclose, isfinite
from statistics import correlation, mean, pstdev

from src import holdings_review as view
from src.holdings_beta import matched_risk_paths


@dataclass(frozen=True)
class Move:
    actual: float
    fitted: float

    @property
    def gap(self):
        if isclose(self.actual, self.fitted, rel_tol=1e-12, abs_tol=1e-10):
            return 0.
        return self.actual - self.fitted


@dataclass(frozen=True)
class StockFit:
    beta: float
    intercept: float
    moves: tuple[Move, ...]


@dataclass(frozen=True)
class RiskWindow:
    dates: tuple[str, ...]
    fund: tuple[float, ...]
    stocks: dict[str, StockFit]
    weights: dict[str, tuple[float, ...]]
    basket: tuple[Move, ...]


def weighted_move(stocks, weights, i):
    """Apply prior closing weights, suppressing floating-point noise on exact offsets."""
    actual = fsum(weights[k][i] * fit.moves[i].actual for k, fit in stocks.items())
    fitted = fsum(weights[k][i] * fit.moves[i].fitted for k, fit in stocks.items())
    return Move(0. if abs(actual) < 1e-12 else actual, fitted)


def _rates(prices):
    return tuple(100 * (b / a - 1) for a, b in pairwise(prices))


def _varies(rates):
    return pstdev(rates) > 1e-10 * max(1, abs(mean(rates)))


def fit_stock(prices, fund):
    """Prices are 85 aligned closes. Fund is 84 daily returns in percent."""
    if len(prices) != 85 or len(fund) != 84:
        raise ValueError("The fit needs 63 earlier returns and 21 later returns.")
    return fit_forward(prices, fund)


def fit_forward(prices, fund):
    """Hold the first 63 returns fixed for the entire subsequent evaluation."""
    rates = _rates(prices)
    if len(rates) != len(fund) or len(fund) <= 63 or not _varies(fund[:63]):
        return None
    x, y = fund[:63], rates[:63]
    mx, my = mean(x), mean(y)
    slope = fsum((a - mx) * (b - my) for a, b in zip(x, y, strict=True)) / fsum((a - mx)**2 for a in x)
    moves = tuple(Move(b, my + slope * (a - mx)) for a, b in zip(fund[63:], rates[63:], strict=True))
    if any(not isfinite(m.fitted) or m.fitted < -100 for m in moves):
        return None
    return StockFit(slope, my - slope * mx, moves)


def adjusted_windows(result, checks, benchmarks, *, now):
    dates, paths, funds, issues = matched_risk_paths(result, checks, benchmarks, now=now, count=85)
    if not funds:
        return {}, issues
    opening = {r["ticker"]: tuple(paths[r["ticker"]].iloc[-22:-1] * r["shares"]) for r in result["positions"]}
    totals = tuple(map(fsum, zip(*opening.values(), strict=True)))
    weights = {k: tuple(v / t for v, t in zip(values, totals, strict=True)) for k, values in opening.items()}
    windows = {}
    for symbol, prices in funds.items():
        fund = _rates(prices)
        if not _varies(fund[:63]):
            issues.append(f"{symbol} · Too little variation in the earlier 63 returns to fit the stocks.")
            continue
        stocks = {name: fit_stock(path, fund) for name, path in paths.items()}
        failed = [name for name, fit in stocks.items() if fit is None]
        if failed:
            issues.append(f"{symbol} · The fit produced an invalid daily return for {', '.join(failed)}.")
            continue
        basket = tuple(weighted_move(stocks, weights, i) for i in range(21))
        windows[symbol] = RiskWindow(dates, fund, stocks, weights, basket)
    return windows, issues


@dataclass(frozen=True)
class JointMoves:
    names: tuple[str, str]
    raw: float | None
    adjusted: float | None
    down: tuple[int, ...]
    below: tuple[int, ...]
    down_below: tuple[int, ...]
    contributions: tuple[float, ...]

    @property
    def worst(self):
        return min(self.below, key=self.contributions.__getitem__, default=None)


def _correlation(x, y):
    if _varies(x) and _varies(y):
        return max(-1., min(1., correlation(x, y)))
    return None


def compare_pairs(window):
    pairs = {}
    for names in combinations(sorted(window.stocks), 2):
        x, y = (window.stocks[k].moves for k in names)
        actual = _correlation([m.actual for m in x], [m.actual for m in y])
        residual = _correlation([m.gap for m in x], [m.gap for m in y])
        down = tuple(i for i, m in enumerate(x) if m.actual < 0 and y[i].actual < 0)
        below = tuple(i for i, m in enumerate(x) if m.gap < 0 and y[i].gap < 0)
        contributions = tuple(fsum(window.weights[k][i] * window.stocks[k].moves[i].gap for k in names)
                              for i in range(21))
        pairs[" / ".join(names)] = JointMoves(names, actual, residual, down, below,
                                               tuple(i for i in below if i in down), contributions)
    return pairs


def _coef(number):
    return "—" if number is None else f"{round(number, 3) or 0:.3f}".replace("-", "−")


def points(value):
    return view.pct(value, unit=" pp")


def describe_fit(st, window, symbol, as_of):
    dates = window.dates
    st.caption(f"Fit each stock to {symbol} using 63 daily returns ending {dates[63]} "
               f"(first close {dates[0]}). Test on {dates[64]} to {dates[-1]} without refitting. "
               f"Shares dated {as_of} held fixed. USD closes exclude dividends, cash, fees and trades.")
    st.caption("Each fitted return is the earlier daily intercept plus beta times that day’s fund return. "
               "The gap is actual minus fitted. A stock can gain and still fall short. "
               "These 21 sessions cannot establish a common cause or predict future losses.")


def portfolio_detail(st, window, i):
    rows = []
    for name, fit in window.stocks.items():
        m = fit.moves[i]
        w = window.weights[name][i]
        rows.append((name, view.pct(w * 100, signed=False), _coef(fit.beta), view.pct(fit.intercept),
                     view.pct(m.actual), view.pct(m.fitted), points(m.gap), points(m.gap * w)))
    total = window.basket[i]
    rows.append(("Portfolio", "100%", "—", "—", view.pct(total.actual), view.pct(total.fitted),
                 points(total.gap), points(total.gap)))
    columns = ("Holding", "Prior weight", "Earlier beta", "Daily intercept", "Actual", "Fitted", "Gap", "Contribution")
    st.html(view._wrap(view._table(f"Portfolio gaps on {window.dates[64+i]}", columns, rows)))
    st.caption("Each contribution uses the previous close’s weight in the full stock portfolio. "
               "Contributions add to the portfolio gap in percentage points before rounding.")


def _pair_row(label, pair, window):
    i = pair.worst
    return (label, _coef(pair.raw), _coef(pair.adjusted), len(pair.down), len(pair.below), len(pair.down_below),
            window.dates[64 + i] if i is not None else "—", points(pair.contributions[i]) if i is not None else "—")


def render_adjusted(st, result, checks, benchmarks, *, now, label, sources):
    windows, issues = adjusted_windows(result, checks, benchmarks, now=now)
    for issue in issues:
        st.caption(issue)
    if not windows:
        return
    symbol = st.selectbox("Adjust daily moves for", list(windows), key="hp-adjusted-fund")
    if symbol not in windows:
        return
    window = windows[symbol]
    st.markdown(f"**{label} · Joint shortfalls vs {symbol}**")
    describe_fit(st, window, symbol, result["positions_as_of"])
    _render_pairs(st, windows, symbol, sources)
    return symbol, windows


def _render_pairs(st, windows, symbol, sources):
    window = windows[symbol]
    pairs = compare_pairs(window)
    ordered = sorted(pairs, key=lambda k: (min((pairs[k].contributions[i] for i in pairs[k].below), default=0), k))
    columns = ("Pair", "Raw correlation", "Gap correlation", "Both down", "Both below fit",
               "Down and below", "Worst joint gap", "Portfolio effect")
    rows = [_pair_row(k, pairs[k], window) for k in ordered]
    st.html(view._wrap(view._table(f"Joint shortfalls vs {symbol}", columns, rows)))
    st.caption("Both correlations use all 21 sessions. A dash means too little variation or no shared shortfall. "
               "The worst day is when the pair contributed most to a shortfall with both below fit. "
               "Pairs overlap, so their effects must be read separately.")
    for source in sources:
        if source.startswith(symbol):
            st.caption(source)
    choice = st.selectbox("Inspect a pair", ordered, key="hp-adjusted-pair")
    if choice not in pairs:
        return
    pair = pairs[choice]
    if len(windows) > 1:
        other = next(k for k in windows if k != symbol)
        alternative = compare_pairs(windows[other])[choice]
        common = sorted(set(pair.below).intersection(alternative.below))
        st.caption(f"Both below fit on {len(pair.below)} days vs {symbol} and {len(alternative.below)} vs {other}. "
                   f"Shared dates across funds · {', '.join(window.dates[64+i] for i in common) or 'None'}.")
    if not pair.below:
        st.caption(f"{choice} had no joint shortfalls vs {symbol}.")
        return
    left, right = pair.names
    days = {window.dates[64+i]: i for i in sorted(pair.below, key=pair.contributions.__getitem__)}
    rows = []
    for day, i in days.items():
        a, b = (window.stocks[k].moves[i] for k in pair.names)
        rows.append((day, view.pct(window.fund[63+i]), view.pct(a.actual), points(a.gap),
                     view.pct(b.actual), points(b.gap), points(pair.contributions[i]), points(window.basket[i].gap)))
    cols = ("Session", symbol, left, f"{left} gap", right, f"{right} gap", "Pair contribution", "Portfolio gap")
    st.html(view._wrap(view._table(f"{choice} vs {symbol}", cols, rows)))
    day = st.selectbox("Trace a shared shortfall", list(days), key="hp-adjusted-date")
    if day in days:
        i = days[day]
        if all(window.stocks[k].moves[i].actual > 0 for k in pair.names):
            st.caption(f"Both gained on {day} but trailed their fitted returns.")
        portfolio_detail(st, window, i)
