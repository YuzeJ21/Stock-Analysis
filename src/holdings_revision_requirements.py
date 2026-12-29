"""Link remaining sales to comparable reports and solve later cash margins at a fixed observed growth rate."""
from dataclasses import dataclass
from fractions import Fraction
from math import isclose, isfinite

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_estimate_benchmark import _pp
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.valuation import DEFAULT_MAX_FCF_MARGIN, discount_projected_fcfs

TITLE = "What growth is still required this year?"
CASH = "Can the observed growth pace support each valuation?"
OPEN = "Check these paths against reported growth"
YTD = "Matched quarters to date"
LATEST = "Latest quarter"


@dataclass(frozen=True)
class Pace:
    reported: Fraction
    prior: Fraction
    prior_left: Fraction
    desired_left: Fraction
    latest: Fraction | None

    @property
    def rate(self):
        return self.reported/self.prior - 1

    @property
    def needed(self):
        return self.desired_left/self.prior_left - 1


def comparison(item, desired):
    model = item.operating
    pairs, tag = model.matched, item.entry.basis
    if (model.next_acceptance or not pairs or pairs[-1][0] != item.result.report
            or any(q.identity != item.result.report.identity or q.identity != p.prior.identity
                   or p.current != q.figures[tag] or p.previous != p.prior.figures[tag]
                   or min(p.current, p.previous) < 0 for q, p in pairs)):
        return
    known = sum(Fraction(p.current) for _, p in pairs)
    previous = sum(Fraction(p.previous) for _, p in pairs)
    if (known != model.earlier_sales + Fraction(item.result.actual) or desired < known
            or not 0 < previous < model.annual_sales):
        return
    last = pairs[-1][1]
    latest = Fraction(last.current)/Fraction(last.previous)-1 if last.previous > 0 else None
    return Pace(known, previous, model.annual_sales-previous, Fraction(desired)-known, latest)


@dataclass(frozen=True)
class Requirement:
    value: Fraction
    margin: Fraction
    exit_cash: Fraction

    @property
    def supported(self):
        return 0 < self.margin <= Fraction(str(DEFAULT_MAX_FCF_MARGIN))


def hurdle(case, point, rate):
    """The first modeled cash flow is fixed. Only subsequent cash and the terminal amount scale."""
    if len(point.rates) < 2 or not Fraction(-1, 2) <= rate <= Fraction(2, 5):
        return
    inputs = case.inputs
    cash = point.first
    flows = [cash]
    for _ in point.rates[1:]:
        cash *= 1 + float(rate)
        flows.append(cash)

    def discounted(values):
        explicit, _, terminal = discount_projected_fcfs(values, wacc=inputs["wacc"],
                                                        terminal_growth=inputs["terminal_growth"])
        return explicit[0], sum(explicit)+terminal

    opening, total = discounted(flows)
    if not 0 < opening < total or not isfinite(total):
        return
    fixed, value = Fraction(str(opening)), Fraction(str(total))
    if fixed >= point.ev:
        return
    scale = (point.ev-fixed)/(value-fixed)
    adjusted = [point.first] + [x*float(scale) for x in flows[1:]]
    if not isclose(discounted(adjusted)[1], point.ev, rel_tol=1e-10):
        return
    return Requirement(value, Fraction(str(inputs["fcf_margin"]))*scale, Fraction(str(cash)))


def render(st, case, points, item, desired, token):
    if not st.checkbox(OPEN, key=token+"-pace"):
        return
    pace = comparison(item, desired)
    if not pace:
        st.caption("Need a positive prior-year sales remainder and matching direct quarterly amounts.")
        return
    basis = {YTD: pace.rate}
    if len(item.operating.matched) > 1 and pace.latest is not None:
        basis[LATEST] = pace.latest
    rows = []
    for label, growth in basis.items():
        continued = pace.prior_left*(1+growth)
        rows.append((label, _percent(growth), _money(continued), _money(pace.desired_left-continued, True),
                     _pp(100*(pace.needed-growth))))
    st.text(f"Prior-year sales after the same quarter · {_money(pace.prior_left)}\n"
            f"Sales needed over the rest of this year · {_money(pace.desired_left)} · "
            f"Required growth {_percent(pace.needed)}", width="stretch")
    st.html(view._wrap(view._table(TITLE, ("Reported period", "YoY growth", "If pace holds",
                                           "Additional sales needed", "Growth gap"), rows)))
    scope = _scope(token, desired, item.operating.matched)
    with st.expander("Trace the reported growth rates"):
        for q, pair in item.operating.matched:
            st.text(f"{pair.prior.period.end} · {_money(pair.previous)} → {q.period.end} · {_money(pair.current)}",
                    width="stretch")
            with st.container(horizontal=True):
                for source in (pair.prior, q):
                    p = source.period
                    st.link_button("Direct 10-Q · "+p.end, p.source_url, key=scope+p.end)
    if len(points[0].rates) == 1:
        st.caption("There is no later explicit forecast year in this DCF.")
        return
    label = (st.radio("Growth pace for years two onward", tuple(basis), key=scope+"-use")
             if len(basis) > 1 else YTD)
    rows = []
    for point in points:
        required = hurdle(case, point, basis[label])
        if required is None:
            st.caption("Later-year pricing needs verifiable cash flows and observed growth between −50% and 40%.")
            return
        margin = _percent(required.margin).removeprefix("+") if required.supported else "Above model limit"
        gap = _pp(100*(required.margin-Fraction(str(case.inputs["fcf_margin"])))) if required.supported else "—"
        rows.append((f"{point.bp/100:.2f}%", _money(point.sales), _money(required.exit_cash),
                     _money(required.value), _percent(required.value/point.ev-1), margin, gap))
    st.html(view._wrap(view._table(CASH, ("Growth input", "Path sales", "Final FCFF at pace", "EV at pace",
                                          "Change vs path", "Margin needed", "Margin gap"), rows)))
    st.caption(f"Keep each path’s own first-year cash flow. Apply {_percent(basis[label])} directly to sales "
               "in every later forecast year. The first comparison keeps the saved margin. The last two columns "
               "solve for a constant later FCFF margin that restores that path’s EV, capped at 45%. WACC and "
               "terminal growth stay fixed. Extending a reported pace is an assumption.")
