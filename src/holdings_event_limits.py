"""Find overlapping operating-plan shortfalls, including recoveries between displayed steps."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from functools import cache
from itertools import pairwise

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_earnings_hurdle import eps_gap_display
from src.holdings_event_valuation import Demand, scenario_path
from src.holdings_portfolio_valuation import _numbers
from src.holdings_scenarios import scenario_dollars, scenario_rate, scenario_weight

_LAST = 10_000


def _point(change, shifts, tick):
    step = Decimal(tick) / 100
    return scenario_path(change, shifts, steps=(step,))[step]


def boundaries(change, shifts, *, case=None):
    """Split the sales × margin quadratic at its vertex. Search each monotone interval."""
    @cache
    def below(tick):
        point = _point(change, shifts, tick)
        if case is None:
            return point.short == 2
        return eps_gap_display(point.cases[case][2], path=False)[0] == "Below"

    cuts = {0, _LAST}
    with localcontext() as ctx:
        ctx.prec = 80
        _, margin, _ = _numbers(*change.plan.operating)
        # In demand mode, earnings change linearly with the scale of the event.
        rate, shift = (Decimal(0), Decimal(0)) if isinstance(shifts, Demand) else _numbers(*shifts)
        rate /= 100
        if rate and shift:
            vertex = -(rate * margin + shift) * _LAST / (2 * rate * shift)
            if 0 < vertex < _LAST:
                cuts.update((int(vertex), int(vertex) + 1))
    events = {0: below(0)}
    for lo, hi in pairwise(sorted(cuts)):
        start = below(lo)
        if start == below(hi):
            continue
        while hi - lo > 1:
            mid = (hi + lo) // 2
            if below(mid) == start:
                lo = mid
            else:
                hi = mid
        events[hi] = below(hi)
    return events


@dataclass(frozen=True)
class Interval:
    start: int
    end: int
    below: frozenset
    known: Decimal
    upper: Decimal
    status: str

    @property
    def label(self):
        first = f"{self.start / 100:.2f}%"
        return first if self.start == self.end else f"{first} to {self.end / 100:.2f}%"


def shortfalls(models):
    """Apply every change at a common event intensity before counting each company once."""
    events = {}
    for name, (change, shifts) in models.items():
        for tick, short in boundaries(change, shifts).items():
            events.setdefault(tick, {})[name] = short
    state = {}
    for tick, stop in pairwise([*sorted(events), _LAST + 1]):
        state.update(events[tick])
        yield tick, stop - 1, frozenset(name for name, short in state.items() if short)


def intervals(values, linked, models, limit):
    if not (0 <= limit <= 100 and models and models.keys() <= linked <= values.keys()):
        raise ValueError("Check the linked companies and use a limit from 0 to 100%.")
    missing = linked - models.keys()
    rows = []
    for tick, end, below in shortfalls(models):
        known = stock_exposure(values, below)[1]
        upper = stock_exposure(values, below | missing)[1]
        label = "Over limit" if known > limit else "Uncertain" if upper > limit else "Within limit"
        rows.append(Interval(tick, end, below, known, upper, label))
    return rows


def render_limits(st, version, values, linked, available, changes):
    if not st.checkbox("Find where shared exposure crosses my limit", key=version+"-crossing"):
        return
    models = {key[0]: (available[key][0], shifts) for key, shifts in changes.items()}
    scope = _scope(version, linked, models)
    raw = st.number_input("Maximum stock weight below both EPS targets (%)", value=None, min_value=0.,
                          max_value=100., key=scope+"-limit")
    if raw is None:
        return
    try:
        limit, = _numbers(raw)
        periods = intervals(values, linked, models, limit)
    except ValueError as exc:
        st.caption(str(exc))
        return
    over = next((p for p in periods if p.known > limit), None)
    peak = max(periods, key=lambda p: p.known)
    if over:
        first = "Already over before the event" if over.start == 0 else f"First over at {over.start / 100:.2f}%"
    elif any(p.upper > limit for p in periods):
        first = "Missing plans could put exposure over the limit"
    else:
        first = "Within your limit across the modeled steps"
    st.text(f"{first} · Peak known weight {scenario_weight(peak.known)} · First reached at "
            f"{peak.start / 100:.2f}% of the assumed changes", width="stretch")
    rows = [(p.label, ", ".join(sorted(p.below)) or "—", scenario_weight(p.known), scenario_weight(p.upper),
             p.status) for p in periods]
    fields = ("Share of event", "Below both", "Known weight", "Including unknowns", "Against my limit")
    st.html(view._wrap(view._table("When earnings shortfalls overlap", fields, rows)))
    st.caption("Each range includes both ends on a 0.01 percentage point grid. A smaller change can be missed. "
               "Equality is within the limit. The upper weight counts every unmodeled linked company as below "
               "both targets. Weights use all stocks and unrounded values. This is a sensitivity test.")
    index = st.selectbox("Inspect the start of an interval", range(len(periods)),
                         index=periods.index(over or peak), format_func=lambda i: periods[i].label,
                         key=_scope(scope, limit))
    tick = periods[index].start
    details = []
    for name, (change, shifts) in models.items():
        try:
            point = _point(change, shifts, tick)
        except ValueError as exc:
            st.caption(f"{name} · {exc}")
            continue
        details.append((name, change.end, scenario_dollars(point.sales), scenario_rate(point.margin),
                        scenario_dollars(point.eps), scenario_dollars(min(c[1] for c in point.cases)),
                        f"{point.short} of 2"))
    fields = ("Company", "Exit", "Sales ($M)", "Margin", "EPS", "Lower EPS target", "Below")
    st.html(view._wrap(view._table("Operating assumptions at the selected boundary", fields, details)))
