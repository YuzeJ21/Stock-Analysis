"""Test the same exit sales against two EPS requirements and an owner's PP&E budget."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.holdings_concentration import stock_exposure
from src.holdings_earnings_hurdle import _plan_bound, eps_gap_display
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_scenarios import scenario_dollars, scenario_weight


@dataclass(frozen=True)
class Funding:
    remaining: Decimal
    required_margin: Decimal
    required_sales: Decimal | None
    earnings: str

    def joint(self, earnings_sales):
        if self.required_sales is None or earnings_sales is None:
            issue = ("Both margins" if self.required_sales is None and earnings_sales is None else
                     "Cash margin" if self.required_sales is None else "Earnings margin")
            return None, issue + " infeasible"
        if self.required_sales == earnings_sales:
            return earnings_sales, "Both"
        if self.required_sales > earnings_sales:
            return self.required_sales, "PP&E"
        return earnings_sales, "EPS"


def funding(point, margin, spending):
    rate, budget = _numbers(margin, spending)
    if budget < 0:
        raise ValueError("Use a nonnegative annual PP&E budget.")
    states = {eps_gap_display(case[2], path=False)[0] for case in point.cases}
    earnings = ("Near a target" if "Near" in states else "Above both" if states == {"Above"} else
                "Below both" if states == {"Below"} else "Between targets")
    with localcontext() as ctx:
        ctx.prec = 100
        remaining = point.sales * rate / 100 - budget
        if abs(remaining) > Decimal("1e20"):
            raise ValueError("Cash after spending falls outside the supported range.")
        # Match the EPS sales computation's precision when comparing the two requirements.
        ctx.prec = 40
        sales = budget * 100 / rate if rate > 0 else Decimal(0) if rate == budget == 0 else None
        return Funding(remaining, budget * 100 / point.sales, sales, earnings)


def _minimum(x, suffix=""):
    if x is None:
        return "Infeasible"
    if x > Decimal("1e20"):
        return "Outside range"
    return _plan_bound(x, suffix=suffix)


def _exposure(st, values, linked, scenarios):
    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1])

    unknown = linked - scenarios.keys()
    st.caption(f"Joint coverage · {weight(scenarios)} of all stock value. Linked but unknown · "
               f"{weight(unknown)} ({', '.join(sorted(unknown)) or 'none'}). "
               "A gap means operating cash alone falls short. Financing, reserves and other uses are excluded.")
    if not scenarios:
        return
    groups = {}
    for name, points in scenarios.items():
        for i, point in enumerate(points):
            key = "Gap" if point.remaining < 0 else "Covered", point.earnings
            groups.setdefault(key, [set(), set()])[i].add(name)
    rows = [(status, eps, weight(before), weight(after), ", ".join(sorted(after)) or "—")
            for (status, eps), (before, after) in sorted(groups.items(), reverse=True)]
    fields = ("PP&E", "EPS", "Plan weight", "Event weight", "Full event holdings")
    st.html(view._wrap(view._table("Earnings and spending across holdings", fields, rows)))
    st.caption("Weights use all stocks at the checked close. Each modeled stock appears once per scenario. "
               "Near means within half a cent of either EPS target. Each company keeps its own exit date.")


def render_exit_funding(st, version, values, linked, paths, inputs, *, demand=None):
    if not st.checkbox("Can exit earnings and reinvestment both hold up?", key=version+"-funding"):
        return
    st.caption("Enter annual operating cash flow as a percentage of sales and planned purchases of property, "
               "plant and equipment in USD millions. Both assumptions stay fixed as sales change. "
               "Use 0 for none. Blank inputs stay unknown. No automatic saves.")
    scenarios, cash, requirements, assumptions = {}, [], [], {}
    for name, path in paths.items():
        prefix, end = inputs[name]
        left, right = st.columns(2)
        rate = left.number_input(f"{name} operating cash margin (%)", value=None, key=prefix+"-ocf")
        budget = right.number_input(f"{name} exit PP&E (USD millions)", min_value=0., value=None, key=prefix+"-capex")
        if rate is None or budget is None:
            continue
        try:
            before, after = (funding(path[step], rate, budget) for step in (0, 100))
        except ValueError as exc:
            st.warning(f"{name} · {exc}")
            continue
        scenarios[name] = before, after
        assumptions[name] = rate, budget
        status = ("New gap" if before.remaining >= 0 > after.remaining else
                  "Gap closed" if before.remaining < 0 <= after.remaining else
                  "Gap in both" if after.remaining < 0 else "Covered in both")
        cash.append((name, str(end), scenario_dollars(before.remaining, signed=True),
                     scenario_dollars(after.remaining, signed=True), status, _minimum(after.required_margin, "%")))
        for multiple, _, _, _, eps_sales, _ in path[100].cases:
            needed, reason = after.joint(eps_sales)
            requirements.append((name, _multiple(multiple), scenario_dollars(path[100].sales),
                                 _minimum(eps_sales), _minimum(after.required_sales), _minimum(needed), reason))
    _exposure(st, values, linked, scenarios)
    if cash:
        st.markdown("**Operating cash after PP&E**")
        fields = ("Holding", "Exit", "Plan ($M)", "Full event ($M)", "Cash coverage", "Event cash margin needed")
        st.html(view._wrap(view._table("Operating cash after PP&E", fields, cash)))
        st.markdown("**Minimum exit sales in USD millions**")
        fields = ("Holding", "Exit P/E", "Event sales", "For EPS", "For PP&E", "For both", "Tighter requirement")
        st.html(view._wrap(view._table("Minimum exit sales in USD millions", fields, requirements)))
        st.caption("The higher sales requirement covers both at the full event margins and fixed diluted shares. "
                   "Minimums round up to meet the exact targets. Infeasible means no positive level of sales "
                   "works at the assumed margin. Check margins or spending before relying on more sales.")
        if demand:
            from src.holdings_demand_limits import render_limits
            render_limits(st, version, paths, demand, assumptions)
    return assumptions
