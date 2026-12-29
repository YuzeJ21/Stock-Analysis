"""Retrospective sensitivity of one hypothetical exchange to relative price changes."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_candidate_limits import Interval, solve
from src.holdings_scenarios import scenario_weight
from src.holdings_watchlist_fit import _paths, _portfolio_paths


@dataclass(frozen=True)
class Close:
    day: str
    basket: dict
    replacement: Fraction

    def exposure(self, source, members, included, size):
        """Revalue fixed shares, including the resulting change to total stock value."""
        sold = self.basket[source] * size
        bought = self.replacement * size
        linked = sum(self.basket[name] for name in members)
        linked += (bought if included else 0) - (sold if source in members else 0)
        return 100 * linked / (sum(self.basket.values()) + bought - sold)


def history(days, prices, values, source):
    """Anchor the candidate quantity to the last close, with no rounding or daily rebalancing."""
    if len(days) != 22 or sorted(set(days)) != list(days) or min(prices) <= 0:
        raise ValueError("Check the price history.")
    units = Fraction(values[-1][source]) / Fraction(prices[-1])
    return tuple(Close(day, {name: Fraction(v) for name, v in basket.items()}, units * Fraction(price))
                 for day, price, basket in zip(days, prices, values, strict=True))


def limits(closes, source, groups, links, cap):
    """Return the binding day and dependency for each edge, even when the edges conflict."""
    sessions = [(c.day, solve(c.basket, source, groups, links, cap, replacement=c.replacement)) for c in closes]
    for assume in ((False, True) if None in links else (False,)):
        edges = [(pair[assume if known is None else known], day, i)
                 for day, joint in sessions
                 for i, (pair, known) in enumerate(zip(joint.bounds, links, strict=True))]
        low = max(edges, key=lambda e: e[0].low)
        high = min(edges, key=lambda e: e[0].high)
        combined = Interval(low[0].low, high[0].high)
        last = sessions[-1][1]
        yield assume, last.certain if assume else last.possible, combined, low, high


def breaches(closes, source, groups, links, cap, size):
    if not 0 < size <= 1:
        raise ValueError("Check the fraction of the reference holding.")
    for i, (group, known) in enumerate(zip(groups, links, strict=True)):
        for linked in ((False, True) if known is None else (known,)):
            path = [(c.day, c.exposure(source, group, linked, size)) for c in closes]
            over = [day for day, value in path if value > cap]
            day, peak = max(path, key=lambda point: point[1])
            yield i, linked, path[-1][1], day, peak, over


def _weight(value):
    with localcontext() as ctx:
        ctx.prec = 100
        return scenario_weight(Decimal(value.numerator) / value.denominator)


def matched_prices(st, profile, candidate, checks, now, as_of, values):
    ticker = candidate.ticker
    paths = _paths(candidate, profile.positions, checks, profile.as_of, now)
    if not paths:
        st.caption(f"{ticker} needs 22 matching closes and split checks with every holding. "
                   "The latest close comparison remains available above.")
        return
    prices, amounts = _portfolio_paths(paths, ticker, profile.positions)
    baskets = [{key[0]: value for key, value in row.items()} for row in amounts]
    dates = tuple(paths[ticker].index)
    if dates[-1] != as_of or baskets[-1] != values:
        st.caption("The latest closing values differ. Recheck the holdings and prices.")
        return
    return dates, prices, baskets


def render_history(st, profile, candidate, checks, now, as_of, values, source, names, groups, links, cap, scope):
    match = matched_prices(st, profile, candidate, checks, now, as_of, values)
    if not match:
        return
    ticker = candidate.ticker
    dates, prices, baskets = match
    closes = history(dates, prices, baskets, source)
    st.caption(f"Exchange a fraction of {source} for equal value in {ticker} at the {as_of} close. "
               f"Revalue those same quantities back to {dates[0]} using today's assumed business links. "
               "This describes sensitivity to past prices. It does not reconstruct your holdings or returns.")
    rows = []
    for assume, last, combined, low, high in limits(closes, source, groups, links, cap):
        case = ("Linked" if assume else "Unlinked") if None in links else "As entered"
        lower = f"{low[1]} · {names[low[2]]}" if combined.low > 1 else "—"
        upper = f"{high[1]} · {names[high[2]]}" if combined.high < 10000 else "—"
        rows.append((case, last.label, combined.label, lower, upper))
    fields = ("Unknown links", "Last close", "All 22 closes", "Lower bound from", "Upper bound from")
    st.html(view._wrap(view._table("Replacement sizes across 22 closes", fields, rows)))
    st.caption("Each bound shows the first date and dependency imposing it. None means no tested size "
               "met every limit on every date. Equality meets the limit.")
    raw = st.number_input(f"Inspect a percentage of {source} replaced by {ticker} (%)", value=None,
                          min_value=0.01, max_value=100., step=0.01, key=_scope(scope, ticker, closes, links, cap))
    if raw is None:
        return
    size = Fraction(str(raw)) / 100
    if (size * 10000).denominator != 1:
        st.caption("Use a percentage with at most two decimal places.")
        return
    rows = []
    for i, linked, last, day, peak, over in breaches(closes, source, groups, links, cap, size):
        rows.append((names[i], "Linked" if linked else "Unlinked", _weight(last), _weight(peak),
                     day, over[0] if over else "—", len(over)))
    fields = ("Dependency", ticker, "Latest", "Peak", "First peak", "First over", "Closes over")
    st.html(view._wrap(view._table("Concentration at the selected replacement size", fields, rows)))
    st.caption(f"Each unknown has two possible rows. Compare each separately against {cap}% using "
               "unrounded weights. Other holdings keep their quantities as the total portfolio value changes.")
