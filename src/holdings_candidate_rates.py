"""How a research alternative changes rate-sensitive stock weight across all supported rate shocks."""
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import first_crossing, stress
from src.holdings_rate_frontier import limits
from src.holdings_replacement_history import _weight
from src.holdings_research_priority import eligible
from src.holdings_split_bounds import Bounds


@dataclass(frozen=True)
class Band:
    start: int
    end: int
    flagged: tuple
    candidate: bool
    before: tuple
    after: tuple
    change: tuple


def bands(values, thresholds, candidate, source, weight, maximum):
    """Known non-crossings are None. A missing threshold is an unmeasured company."""
    weight = Fraction(weight)
    if (source not in values or candidate in values or candidate not in thresholds or min(values.values()) <= 0
            or not 0 < weight <= 100 or maximum < 0):
        raise ValueError("Check the candidate, reference holding and stock weight.")
    total = sum(map(Fraction, values.values()))
    parts = {k: 100 * Fraction(v) / total for k, v in values.items()}
    if weight > parts[source]:
        raise ValueError("The reference holding cannot supply this percentage of stock value.")
    unknown = sum(parts[name] for name in parts.keys() - thresholds.keys())
    edges = sorted({0, maximum+1} | {v for v in thresholds.values() if v is not None and 0 <= v <= maximum})
    for start, stop in pairwise(edges):
        hit = {name for name, threshold in thresholds.items() if threshold is not None and start >= threshold}
        exposed = tuple(name for name in values if name in hit)
        lower = sum((parts[n] for n in exposed), Fraction(0))
        shift = weight * ((candidate in hit) - (source in hit))
        # An unmeasured source can already contribute the exchanged weight. Use the same
        # unknown state on both sides so unchanged unmeasured holdings cancel in the change.
        uncertain = weight if source not in thresholds else 0
        yield Band(start, stop-1, exposed, candidate in hit, (lower, lower + unknown),
                   (lower + shift, lower + unknown + shift - uncertain), (shift - uncertain, shift))


def _format(pair, *, change=False):
    low, high = pair
    def signed(x):
        prefix = "−" if x < 0 else "+" if change and x > 0 else ""
        label = _weight(abs(x))
        return prefix + (label.removesuffix("%") if change else label)
    return signed(low) if low == high else f"{signed(low)} to {signed(high)}"


@dataclass(frozen=True)
class Pair:
    first: str
    second: str
    amount: Decimal
    business: Bounds
    values: dict
    day: str
    links: tuple

    @property
    def removed(self):
        first = Fraction(self.amount)
        return {self.first: first, self.second: self.business.possible.weight - first}

    def effect(self, members, linked):
        return sum(v * (linked - (k in members)) for k, v in self.removed.items())


def _combined(pair, flagged, linked, cap, *, upper):
    """Intersect business and rate limits using the same first-source amount and the same basket."""
    span = pair.business.certain if upper else pair.business.possible
    total = sum(map(Fraction, pair.values.values()))
    current = 100 * sum(Fraction(pair.values[k]) for k in flagged) / total
    gap = current + span.weight * (linked - (pair.second in flagged)) - cap
    slope = (pair.second in flagged) - (pair.first in flagged)
    if slope > 0:
        span = replace(span, high=min(span.high, -gap))
    elif slope < 0:
        span = replace(span, low=max(span.low, gap))
    elif gap > 0:
        span = replace(span, low=span.weight, high=Fraction(0))
    return span, current + pair.effect(flagged, linked), pair.effect(flagged, linked)


def combined(pair, thresholds, candidate, maximum, cap):
    """Missing models never narrow the best case, and may be fully exposed in the worst case."""
    missing = pair.values.keys() - thresholds.keys()
    points = sorted({0, maximum+1} | {v for v in thresholds.values() if v is not None and 0 <= v <= maximum})
    for start, stop in pairwise(points):
        hit = {name for name, threshold in thresholds.items() if threshold is not None and start >= threshold}
        flagged, linked = hit & pair.values.keys(), candidate in hit
        possible, low, more = _combined(pair, flagged, linked, cap, upper=False)
        certain, high, less = _combined(pair, flagged | missing, linked, cap, upper=True)
        x = Fraction(pair.amount)
        status = ("Within both" if certain.low <= x <= certain.high else "Depends on unknowns"
                  if possible.low <= x <= possible.high else "Outside limits")
        yield start, stop-1, (low, high), (less, more), possible, certain, status


def _paired(st, pair, candidate, thresholds, maximum, scope):
    first, second = pair.first, pair.second
    st.text(f"Same split for {candidate} · {first} {_weight(pair.removed[first])} · "
            f"{second} {_weight(pair.removed[second])} of all stock value", width="stretch")
    cap = st.number_input("Maximum stock weight flagged under the rate shock (%)", min_value=0., max_value=100.,
                          value=None, key=_scope(scope, pair, "joint"))
    if cap is None:
        return
    links = []
    for name, members, known in pair.links:
        shift = pair.effect(members, known is True), pair.effect(members, known is not False)
        links.append((name, _format(shift, change=True)))
    st.html(view._wrap(view._table("Business exposure changes for my split", ("Dependency", "Change (pp)"), links)))
    rows = []
    for start, end, after, change, best, worst, status in combined(
            pair, thresholds, candidate, maximum, Fraction(str(cap))):
        period = str(start) if start == end else f"{start} to {end}"
        rows.append((period, _format(after), _format(change, change=True), status, best.first_label, worst.first_label))
    fields = ("WACC rise (bp)", "Flagged with split", "Change (pp)", "My split",
              f"{first} possible", f"{first} regardless of unknowns")
    st.html(view._wrap(view._table("Splits meeting both business and rate limits", fields, rows)))
    st.caption(f"Keep the candidate weight fixed. The last two columns vary the share from {first}, with the rest "
               f"from {second}. Both are percentages of all stocks. Possible assumes unmeasured holdings are clear "
               "and unknown business links are absent. The last column assumes all are exposed. The selected split "
               "uses unrounded weights. A positive change means more stock value is exposed.")


def _exchange(st, profile, checks, now, thresholds, candidate, maximum, token, pair):
    from src.holdings_shared_theses import _prices
    values, day = _prices(profile, checks, now)
    if not values:
        st.caption("Check every held stock’s closing date, price and splits for the weight comparison.")
        return
    scope = _scope(token, values, day, thresholds, maximum)
    if pair and pair.values == values and pair.day == day and st.checkbox(
            "Check the same two-holding split against both limits", key=scope+"-combined"):
        _paired(st, pair, candidate, thresholds, maximum, scope)
        return
    source = st.selectbox("Holding to compare at equal stock value", list(values), index=None, key=scope+"-source")
    if source not in values:
        return
    weight = st.number_input(f"Hypothetical {candidate} share of all stocks (%)", value=None, min_value=0.,
                             max_value=100., key=_scope(scope, source))
    if not weight:
        return
    try:
        ranges = tuple(bands(values, thresholds, candidate, source, Fraction(str(weight)), maximum))
    except ValueError as exc:
        st.caption(str(exc))
        return
    rows = []
    for b in ranges:
        period = str(b.start) if b.start == b.end else f"{b.start} to {b.end}"
        rows.append((period, ", ".join(b.flagged) or "None", "Yes" if b.candidate else "No",
                     _format(b.before), _format(b.after), _format(b.change, change=True)))
    fields = ("WACC rise (bp)", "Flagged holdings now", f"{candidate} flagged?", "Before", "With candidate",
              "Change (pp)")
    st.html(view._wrap(view._table("Stock value exposed under the same shock", fields, rows)))
    st.caption(f"Move {weight:g}% of all stock value from {source} to {candidate} in a hypothetical comparison "
               f"at the {day} close. Endpoints include ties. Unknown models can be flagged or clear. The change "
               "uses the same unknown state on both sides and is in percentage points of the full stock portfolio. "
               "Model sensitivity cannot predict a share-price decline.")


def render(st, profile, watchlist, key, records, checks, now, token, *, pair=None):
    if not any(eligible((key, p.identity), profile, watchlist) for p in profile.positions):
        return
    if not st.checkbox("Would this candidate change my exposure to higher discount rates?", key=token+"-rate-risk"):
        return
    context = dict(issuers={k: watchlist[k][0] for k in records}, checks=checks, now=now,
                   inventories={k: r.inventory for k, r in records.items()},
                   coverage={k: r.coverage for k, r in records.items()}, incomplete=set())
    cases = {}
    for identity, record in records.items():
        case, issue = verified_dcf(identity, record.saves, context, st.session_state, profile.revision)
        if case:
            try:
                stress(case, 0, 0)
            except ValueError as exc:
                issue = str(exc)
        if issue:
            st.caption(f"{identity[0]} · Unmeasured. {issue}")
        else:
            cases[identity[0]] = case
    candidate = key[0]
    if candidate not in cases:
        st.caption("Need a verified positive cash flow model for the candidate to compare financing shocks.")
        return
    maximum, max_cut = limits(cases)
    scope = _scope(token, "candidate-rates", key, profile.revision,
                   [(n, c.saved, c.filing, c.inputs, c.model["enterprise_value"]) for n, c in cases.items()])
    st.caption("Revalue each company’s own projected cash flows on its latest checked 10-K. Compare percentage "
               "declines in model enterprise value. The supported range is common to all measured models.")
    decline = st.number_input("EV decline to flag for this comparison (%)", min_value=.01, max_value=99.99,
                              value=None, key=scope+"-decline")
    cut = st.number_input("Common cut to terminal growth (bp)", min_value=0, max_value=max_cut, step=1,
                          value=None, key=scope+"-cut") if max_cut else 0
    if decline is None or cut is None:
        return
    thresholds, rows = {}, []
    for name, case in cases.items():
        crossing = first_crossing(case, cut, decline)
        threshold = crossing if crossing is not None and crossing <= maximum else None
        thresholds[name] = threshold
        rows.append((name, case.saved[:10], case.filing["period_end"], f"{case.inputs['wacc']:.2%}",
                     f"{case.inputs['terminal_growth']:.2%}", f"+{threshold} bp" if threshold is not None else "Not reached"))
    fields = ("Company", "Saved UTC", "Annual base", "WACC", "Terminal growth", "First WACC rise")
    st.html(view._wrap(view._table("Candidate and holding sensitivity thresholds", fields, rows)))
    st.caption(f"First whole basis point reaching a {decline:g}% EV decline after a {cut} bp terminal growth cut. "
               f"Tested from 0 to {maximum} bp inclusive. A zero crossing means the growth cut alone suffices.")
    with st.expander("Check the annual bases for this shock"):
        for name, case in cases.items():
            st.link_button(f"{name} · Model saved {case.saved}", case.filing["source_url"], key=_scope(scope, name))
    _exchange(st, profile, checks, now, thresholds, candidate, maximum, _scope(scope, cut, decline), pair)
