"""Bound joint demand effects without assuming two exposed shares of sales are disjoint."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_demand_replay import _current_change
from src.holdings_earnings_hurdle import _operating_decimals
from src.holdings_event_valuation import Point, scenario_path
from src.holdings_exit_funding import funding
from src.holdings_portfolio_valuation import _numbers
from src.holdings_scenarios import scenario_dollars, scenario_weight


@dataclass(frozen=True)
class Joint:
    overlap: Decimal
    order: str
    point: Point


def endpoints(change, first, second):
    """Effects are affine in the intersection at either order, so endpoints bound sales and EPS."""
    sales, margin, shares = _numbers(*change.plan.operating)
    a, x, flow_a = _numbers(first.change, first.exposed, first.flow)
    b, y, flow_b = _numbers(second.change, second.exposed, second.flow)
    with localcontext() as ctx:
        ctx.prec = 120
        low, high = max(Decimal(0), x+y-100), min(x, y)
        rows = []
        for overlap in sorted({low, high}):
            # Affected twice means a product of two growth factors on the common portion.
            both = sales * overlap * a * b / 1_000_000
            revenue = sales * (1 + (x*a + y*b) / 10000) + both
            if revenue <= 0:
                raise ValueError("At least one overlap removes all sales.")
            earnings = sales * (margin / 100 + (x*a*flow_a + y*b*flow_b) / 1_000_000)
            orders = (("A then B", flow_b), ("B then A", flow_a)) if both and flow_a != flow_b else (
                ("Either", flow_a),)
            for order, last in orders:
                amount = earnings + both * last / 100
                revised = 100 * amount / revenue
                _, eps, cases = _operating_decimals(change.updated, revenue, revised, shares, earnings=amount)
                rows.append(Joint(overlap, order, Point(revenue, revised, eps, tuple(cases))))
        return tuple(rows)


def _model(key, plans, items, available, companies, close):
    shocks, budgets, singles = {}, set(), {}
    chosen = None
    for label, plan, item in zip(("A", "B"), plans, items, strict=True):
        if key not in plan.identities:
            continue
        line = next((line for line in item.items if line.identity == key), None)
        if not line:
            raise ValueError(f"Missing inputs for event {label}.")
        change, issue = _current_change(item, line, available, companies, close)
        if issue:
            raise ValueError(issue)
        if chosen and (change.plan != chosen.plan or change.current != chosen.current
                       or change.end != chosen.end or change.updated != chosen.updated):
            raise ValueError("Events refer to different operating plans or targets.")
        chosen = change
        budgets.add((line.margin, line.spending))
        shocks[label] = item.shock(line)
        singles[label] = scenario_path(change, shocks[label], steps=(100,))[100]
    if len(shocks) == 2:
        cases = endpoints(chosen, shocks["A"], shocks["B"])
    else:
        label, point = next(iter(singles.items()))
        cases = (Joint(Decimal(0), label + " only", point),)
    cash = ()
    if len(budgets) == 1:
        rate, budget = budgets.pop()
        if rate is not None:
            try:
                cash = tuple(funding(row.point, rate, budget).remaining for row in cases)
            except ValueError:
                pass
    return chosen, singles, cases, cash


def _bounds(flags):
    if not flags:
        return "Unknown"
    return "All cases" if all(flags) else "Some cases" if any(flags) else "None"


def _review(st, plans, items, available, companies, result):
    values = stock_values(result["positions"])
    ids = tuple(dict.fromkeys(key for plan in plans for key in plan.identities))
    rows, details = [], {}
    categories = {"Below both EPS targets": {}, "Cash shortfall": {}, "Below both only in combination": {}}
    for key in ids:
        name = key[0]
        if any(key not in plan.identities for plan in plans):
            categories["Below both only in combination"][name] = "None"
        try:
            change, singles, cases, cash = _model(key, plans, items, available, companies, result["as_of"])
        except ValueError as exc:
            st.caption(f"{name} · {exc}")
            continue
        short = [c.point.short == 2 for c in cases]
        incremental = len(singles) == 2 and all(p.short != 2 for p in singles.values())
        flags = (short, [v < 0 for v in cash], [incremental and value for value in short])
        for category, answers in zip(categories.values(), flags, strict=True):
            category[name] = _bounds(answers)
        solo = [scenario_dollars(singles[k].eps) if k in singles else "—" for k in ("A", "B")]
        eps = [c.point.eps for c in cases]
        rows.append((name, str(change.end), *solo, scenario_dollars(min(eps)), scenario_dollars(max(eps)),
                     *(category[name] for category in categories.values())))
        details[name] = change, cases, cash
    fields = ("Holding", "Exit", "A EPS", "B EPS", "Lowest joint EPS", "Highest joint EPS", *categories)
    st.html(view._wrap(view._table("Two events at the same close", fields, rows)))

    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1])

    linked = {k[0] for k in ids}
    exposure = []
    for label, states in categories.items():
        fixed = {name for name, state in states.items() if state == "All cases"}
        possible = {name for name, state in states.items() if state == "Some cases"}
        unknown = {name for name in linked if states.get(name, "Unknown") == "Unknown"}
        exposure.append((label, weight(fixed), weight(possible), weight(unknown), weight(fixed | possible | unknown)))
    st.html(view._wrap(view._table("Joint exposure across all stocks",
                                  ("Condition", "All cases", "Depends on overlap or order", "Unknown", "Upper bound"),
                                  exposure)))
    st.caption(f"At the {result['as_of']} close each holding counts once per condition. Upper bounds include "
               "unknown linked holdings. An absent event link assumes no effect from that event. Missing inputs "
               "on a linked holding stay unknown. Cash needs matching cash margin and spending assumptions. "
               "Below both means EPS misses each target by at least half a cent.")
    if not details:
        return
    name = st.selectbox("Inspect overlap and event order", list(details), key=_scope(items, tuple(details)))
    change, cases, cash = details[name]
    rows = []
    for i, row in enumerate(cases):
        point = row.point
        rows.append((row.order, f"{row.overlap:,f}%", scenario_dollars(point.sales), scenario_dollars(point.eps),
                     *(scenario_dollars(c[2], signed=True) for c in point.cases),
                     scenario_dollars(cash[i], signed=True) if cash else "—"))
    fields = ("Order", "Sales in both", "Sales ($M)", "EPS",
              *(f"Gap vs {scenario_dollars(case[1])}" for case in change.updated), "After PP&E ($M)")
    st.html(view._wrap(view._table("Joint sales and earnings endpoints", fields, rows)))


def render_joint(st, item, plan, history, plans, companies, available, result, token):
    choices = [r for r in reversed(history) if r.event in plans and r.event != item.event
               and r.matches(plans[r.event]) and set(plan.identities).intersection(plans[r.event].identities)
               and plans[r.event].event.casefold() != plan.event.casefold()]
    if not choices or item.close > result["as_of"]:
        return
    scope = _scope(token, item, choices, result["as_of"])
    if not st.checkbox("What if two demand shocks overlap?", key=scope):
        return
    select = st.selectbox("Second saved event", range(len(choices)), key=scope+"-event",
                          format_func=lambda i: f"{plans[choices[i].event].event} · {choices[i].demand}% · "
                                                f"{choices[i].saved_at}")
    other = choices[select]
    second = plans[other.event]
    st.text(f"A · {plan.event} · {item.demand}%\nB · {second.event} · {other.demand}%\n{second.question}",
            width="stretch")
    from src.holdings_demand_replay import _assumptions
    _assumptions(st, other, second)
    st.caption("Use only for distinct changes that can happen together. Exposed sales overlap by at least the sum "
               "of the two shares above 100% and at most the smaller share. On shared sales, the second change "
               "applies to the amount left by the first. Each event uses its own earnings per changed dollar. "
               "Testing both orders at both overlap limits bounds the combined effects. These are scenarios, "
               "with no probabilities assigned.")
    if st.checkbox("Treat these as distinct events that can compound", key=_scope(scope, select, result["positions"])):
        _review(st, (plan, second), (item, other), available, companies, result)
