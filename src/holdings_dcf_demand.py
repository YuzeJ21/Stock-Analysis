"""Bound the first portfolio threshold crossing under demand pressure on selected business links."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from math import ceil

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_scenarios import scenario_weight

_END = 10000  # Exclusive. Keep modeled sales positive even with full exposure.


@dataclass(frozen=True)
class Crossing:
    earliest: int
    latest: int


@dataclass(frozen=True)
class Band:
    first: int
    last: int
    flagged: frozenset
    uncertain: frozenset
    lower: Decimal
    upper: Decimal
    status: str


def crossing(rate_drop, threshold, share):
    """One tick of common demand loss removes share / 1,000,000 of remaining EV at fixed margins."""
    if rate_drop is None:
        return Crossing(0, _END)
    gap = Fraction(str(threshold)) - Fraction(str(rate_drop))
    if gap <= 0:
        return Crossing(0, 0)
    needed = gap * 1_000_000 / (100 - Fraction(str(rate_drop)))
    if share is None:
        return Crossing(min(_END, ceil(needed / 100)), _END)
    exposure = Fraction(str(share))
    if not 0 <= exposure <= 100:
        raise ValueError("Enter a sales share from zero to 100%.")
    tick = min(_END, ceil(needed / exposure)) if exposure else _END
    return Crossing(tick, tick)


def intervals(values, targets, limit):
    """Only change a holding's state when it reaches a possible or known boundary. Keep ties together."""
    edges = sorted({0, _END} | {t for row in targets.values() for t in (row.earliest, row.latest)})
    cap = Decimal(str(limit))
    for first, stop in pairwise(edges):
        certain = frozenset(n for n, row in targets.items() if row.latest <= first)
        unknown = frozenset(n for n, row in targets.items() if row.earliest <= first < row.latest)
        lower = stock_exposure(values, certain)[1]
        upper = stock_exposure(values, certain | unknown)[1]
        status = "Over limit" if lower > cap else "Uncertain" if upper > cap else "Within limit"
        yield Band(first, stop-1, certain, unknown, lower, upper, status)


def _pct(tick):
    return f"{tick / 100:.2f}%" if tick < _END else "No crossing"


def _levels(st, spans, title):
    levels = []
    for row in spans:
        span = _pct(row.first) if row.first == row.last else f"{_pct(row.first)} to {_pct(row.last)}"
        levels.append((span, ", ".join(sorted(row.flagged)) or "None", ", ".join(sorted(row.uncertain)) or "None",
                       scenario_weight(row.lower), scenario_weight(row.upper), row.status))
    st.html(view._wrap(view._table(title, ("Demand loss", "Flagged", "Unknown", "Minimum", "Maximum", "vs limit"),
                                  levels)))


def equity_crossing(item, decline, share):
    """Only the operating EV after the rate shock scales with sales. Net claims stay fixed."""
    if item is None or item.original <= 0:
        return Crossing(0, _END)
    gap = Fraction(item.ending) - Fraction(item.original) * (1 - Fraction(str(decline))/100)
    if gap <= 0:
        return Crossing(0, 0)
    operating = Fraction(item.ending)+Fraction(item.capital.net)
    required = gap * 1_000_000 / operating
    if share is None:
        return Crossing(min(_END, ceil(required/100)), _END)
    exposure = Fraction(str(share))
    if not 0 <= exposure <= 100:
        raise ValueError("Enter a sales share from zero to 100%.")
    tick = min(_END, ceil(required/exposure)) if exposure else _END
    return Crossing(tick, tick)


def _equity(st, values, targets, equity, decline, shares, linked, cap):
    common = {n: equity_crossing(equity.get(n), decline, shares.get(n) if n in linked else 0) for n in values}
    rows = []
    for label, data in (("Enterprise value", targets), ("Assumed common equity", common)):
        spans = list(intervals(values, data, cap))
        possible = next((s.first for s in spans if s.status != "Within limit"), _END)
        known = next((s.first for s in spans if s.status == "Over limit"), _END)
        names = next((s.flagged for s in spans if s.first == known), ())
        rows.append((label, _pct(possible), _pct(known), ", ".join(sorted(names)) or "—"))
    st.html(view._wrap(view._table("Does financing change the demand loss that breaches the limit?",
                                  ("Measure", "First possible", "First verified by models", "Flagged at that loss"),
                                  rows)))
    _levels(st, intervals(values, common, cap), "Common equity exposure as linked demand falls")
    st.caption(f"Both tests use the same {decline:g}% decline threshold and {cap:g}% stock weight limit. "
               "Only operating value falls with sales. Initial net claims and share counts stay fixed. "
               "A positive starting residual that falls to zero or below has crossed the threshold. A missing "
               "or nonpositive starting residual remains unknown. Revised financing cases are excluded.")


def render(st, groups, memberships, values, results, decline, token, *, equity=None):
    key = _scope(token, groups, results, values, decline, equity, "demand-limit")
    if not st.checkbox("How much weaker demand would put my portfolio over a limit?", key=key):
        return
    st.caption(f"Keep the rate changes above across all holdings. Use the same demand decline on the exposed "
               f"sales of the selected businesses in every projected year, including the terminal period. "
               f"Keep FCFF margins fixed. A modeled EV decline of at least {decline:g}% flags a holding.")
    st.caption("For overlapping links enter one combined sales share per company, counting common revenue once. "
               "Leave it blank to test all shares from 0% to 100%. Zero explicitly excludes this demand effect. "
               "Unlinked companies face only the rate scenario.")
    cap = st.number_input("Maximum stock weight flagged (%)", min_value=0., max_value=100., value=None,
                          key=key+"-limit")
    linked = {k[0] for k in memberships}
    shares = {}
    for identity, links in memberships.items():
        name = identity[0]
        need_equity = equity and name in equity and equity[name].flag(decline) == "Below threshold"
        if name in results and (results[name].drop < decline or need_equity):
            refs = ", ".join(f"#{n}" for n in sorted(links))
            shares[name] = st.number_input(f"{name} · Combined share of sales exposed (%)", 0., 100., value=None,
                                           key=key+"-"+name, help=f"Selected links {refs}")
    if cap is None:
        return
    targets, detail = {}, []
    for name in values:
        model = results.get(name)
        base = model.drop if model else None
        share = shares.get(name) if name in linked else 0
        exact = (100 * (1-Fraction(str(model.ending))/Fraction(str(model.original)))) if model else None
        target = targets[name] = crossing(exact, decline, share)
        if model is None:
            share_label, boundary = "No model", "Unknown"
        elif target.latest == 0:
            share_label, boundary = "Not needed", "Already flagged"
        else:
            share_label = "Rates only" if name not in linked else "Unknown" if share is None else f"{share:g}%"
            boundary = ("Possible from " if target.earliest != target.latest else "") + _pct(target.earliest)
        detail.append((name, scenario_weight(stock_exposure(values, {name})[1]), share_label,
                       scenario_weight(base) if model else "—", boundary))
    rows = list(intervals(values, targets, cap))
    possible = next((row.first for row in rows if row.status != "Within limit"), _END)
    certain = next((row.first for row in rows if row.status == "Over limit"), _END)
    st.text(f"First possible breach · {_pct(possible)}   |   First breach from modeled stocks alone · {_pct(certain)}")
    _levels(st, rows, "Portfolio exposure as linked demand falls")
    st.html(view._wrap(view._table("When each holding crosses its EV threshold",
                                  ("Holding", "Stock weight", "Exposed sales", "Rate decline in EV", "Demand loss"),
                                  detail)))
    st.caption("0% means rates alone. Demand losses run through 99.99% in 0.01 percentage point steps. "
               "Equality with the stock weight limit is allowed. Missing models stay unknown at every step. "
               "These are hypothetical exposures, with the same checked stock weights throughout.")
    if equity:
        _equity(st, values, targets, equity, decline, shares, linked, cap)
