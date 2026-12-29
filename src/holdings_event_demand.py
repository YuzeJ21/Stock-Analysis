"""One demand shock, with a separate exposed revenue share and earnings effect per company."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, localcontext

from src import holdings_review as view
from src.holdings_earnings_hurdle import _plan_bound
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_scenarios import scenario_dollars


@dataclass(frozen=True)
class Demand:
    change: float
    exposed: float
    flow: float

    def __post_init__(self):
        _numbers(self.change, self.exposed, self.flow)
        if self.change < -100 or not 0 <= self.exposed <= 100:
            raise ValueError("Use a demand change of at least −100% and an exposed share from 0 to 100%.")

    def project(self, sales, margin, fraction):
        with localcontext() as ctx:
            ctx.prec = 90
            rate, share, flow = _numbers(self.change, self.exposed, self.flow)
            affected = sales * share / 100
            delta = affected * rate / 100 * fraction
            revenue = sales + delta
            if revenue <= 0:
                raise ValueError("The assumption removes all sales. Exit margin is undefined.")
            change = delta * flow / 100
            earnings = sales * margin / 100 + change
            return revenue, earnings, earnings * 100 / revenue, affected, delta, change

    def required(self, sales, margin, needed):
        """Solve for the change in affected sales that reaches the exact earnings hurdle."""
        with localcontext() as ctx:
            ctx.prec = 40
            _, share, flow = _numbers(self.change, self.exposed, self.flow)
            slope = sales * share * flow / 1_000_000
            gap = ctx.plus(needed) - sales * margin / 100
            if not slope:
                return "Already met · no effect" if gap <= 0 else "Unreachable · no effect"
            threshold = gap / slope
            if slope > 0 and threshold <= -100:
                return "Any valid change"
            if slope < 0 and (threshold < -100 or (threshold == -100 and share == 100)):
                return "Unreachable"
            if abs(threshold) > Decimal("1e20"):
                return "Outside range"
            if slope < 0:
                return "At most " + _plan_bound(threshold, suffix="%", rounding=ROUND_FLOOR)
            return "At least " + _plan_bound(threshold, suffix="%")


def render_demand(st, changes, available, paths):
    effects, hurdles = [], []
    for key, demand in changes.items():
        change = available[key][0]
        sales, margin, _ = _numbers(*change.plan.operating)
        _, _, _, exposed, delta, earnings = demand.project(sales, margin, Decimal(1))
        start, end = paths[key[0]][0], paths[key[0]][100]
        effects.append((key[0], str(change.end), scenario_dollars(exposed), scenario_dollars(delta, signed=True),
                        scenario_dollars(earnings, signed=True), scenario_dollars(start.eps), scenario_dollars(end.eps)))
        for multiple, target, _, needed, _, _ in end.cases:
            hurdles.append((key[0], _multiple(multiple), scenario_dollars(target),
                            demand.required(sales, margin, needed)))
    st.markdown("**How demand reaches earnings**")
    fields = ("Holding", "Exit", "Exposed sales ($M)", "Sales change ($M)", "Earnings change ($M)", "Plan EPS", "Event EPS")
    st.html(view._wrap(view._table("Demand through exposed sales", fields, effects)))
    fields = ("Holding", "Exit P/E", "Required EPS", "Change in exposed sales needed")
    st.html(view._wrap(view._table("Demand needed for each earnings target", fields, hurdles)))
    st.caption("The last column solves for the total demand change from the original plan, holding the exposed "
               "share and earnings effect fixed. At most means more sales reduce earnings under your assumptions. "
               "Demand cannot fall more than 100% and total sales must stay positive. These thresholds use exact "
               "EPS targets. The sensitivity steps below scale the demand change from zero to your entered value.")
