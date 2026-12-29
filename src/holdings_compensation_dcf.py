"""Temporary versus persistent incremental cost at the latest filed share of sales."""
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate
from math import isclose

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_compensation import _decimal
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_progress import verified_dcf
from src.holdings_scenarios import scenario_dollars, scenario_weight


@dataclass(frozen=True)
class Impact:
    original: Fraction
    margin: Fraction
    cost: Fraction
    temporary: tuple[Fraction, ...]
    ongoing: Fraction | None

    def first(self, threshold):
        return next((i for i, drop in enumerate(self.temporary, 1) if drop >= threshold), None)

    def price(self, decline):
        if decline is None:
            return "Unpriced"
        return scenario_dollars(_decimal(self.original * (1-decline)))


def impact(case, annual, percent):
    reference = annual.current.period
    revenue = reference.facts.get("revenue")
    if (not annual.awards or annual.awards.filing != case.annual.source_url
            or (reference.duration, reference.accession, reference.source_url) !=
               (case.annual.duration, case.annual.accession, case.annual.source_url)
            or not revenue or revenue != case.annual.facts.get("revenue")
            or revenue.definition[1] == "SalesRevenueGoodsNet" or revenue.value <= 0):
        raise ValueError("Match the annual sales definition, amount and inspected 10-K.")
    margin = Fraction(str(case.inputs["fcf_margin"]))
    model = case.model
    value = Fraction(str(model["enterprise_value"]))
    flows = tuple(Fraction(str(x)) for x in model["discounted_fcfs"])
    terminal = Fraction(str(model["discounted_terminal_value"]))
    if (not 0 <= percent <= 100 or margin <= 0 or value <= 0 or terminal <= 0
            or not flows or min(flows) <= 0 or not isclose(sum(flows)+terminal, value, rel_tol=1e-12)
            or model["assumptions"]["source_revenue"] != revenue.value):
        raise ValueError("Need positive cash flows that reconcile to the saved sales and enterprise value.")
    cost = Fraction(annual.awards.current) * percent / (100 * Fraction(str(revenue.value)))
    # The cost follows the same sales path as FCFF. Temporary cases revert before the terminal year.
    fraction = cost / margin
    return Impact(value, margin, cost, tuple(pv * fraction / value for pv in accumulate(flows)),
                  fraction if fraction < 1 else None)


def _pct(fraction):
    return scenario_weight(_decimal(100*fraction)) if fraction is not None else "Unknown"


def _exposure(st, results, values, threshold):
    if not values:
        return
    rows = []
    for label, get in (("First year", lambda r: r.temporary[0]),
                       ("Through forecast", lambda r: r.temporary[-1]), ("Continuing", lambda r: r.ongoing)):
        known = {name: get(row) for name, row in results.items() if get(row) is not None}
        names = {name for name, drop in known.items() if drop >= threshold}
        unknown = values.keys() - known.keys()
        rows.append((label, ", ".join(sorted(names)) or "None", ", ".join(sorted(unknown)) or "None",
                     scenario_weight(stock_exposure(values, names)[1]),
                     scenario_weight(stock_exposure(values, names | unknown)[1])))
    st.html(view._wrap(view._table("Stock weight reaching the valuation decline",
                                  ("Duration", "Flagged", "Unknown", "Known weight", "Including all unknown"), rows)))
    st.caption("Bounds use all confirmed stock positions. Each duration is a separate scenario.")


def render(st, cases, profile, context, history, cost, key, values):
    eligible = {}
    for identity, annual in cases.items():
        if not annual.awards:
            continue
        name = identity[0]
        case, issue = verified_dcf(identity, history.get(identity, ()), context, st.session_state, profile.revision)
        if case:
            try:
                eligible[name] = case, impact(case, annual, cost)
            except (ValueError, TypeError, ArithmeticError, KeyError) as exc:
                issue = str(exc) if isinstance(exc, ValueError) else "Cannot reconcile these inputs."
        if issue:
            st.caption(f"{name} · {issue}")
    if not eligible:
        return
    token = _scope(key, cost, [(n, c.saved, c.inputs, r) for n, (c, r) in eligible.items()])
    st.caption(f"Model {cost}% of the latest annual share-based compensation as an additional cost, "
               "held at the same percentage of projected sales. Subtract that cost from free cash flow to the "
               "firm (FCFF) only in affected years. Keep growth and discount rates fixed. No separate share "
               "count, tax or financing change enters this calculation.")
    rows = [(name, case.saved, view.exact_usd(_decimal(Fraction(str(case.annual.facts['revenue'].value)))),
             _pct(row.margin), _pct(row.cost), _pct(row.margin-row.cost))
            for name, (case, row) in eligible.items()]
    st.html(view._wrap(view._table("Review the incremental cost before repricing",
                                  ("Holding", "DCF saved", "Annual sales", "FCFF margin", "Cost / sales",
                                   "During cost"), rows)))
    names = st.multiselect("Models where this cost is additional to my saved margin", sorted(eligible),
                           key=token+"-companies")
    st.caption("Leave a company out if the cost is already reflected in the model or if you are unsure. "
               "The saved DCF remains unchanged. All results are hypothetical enterprise values in USD.")
    if not names:
        return
    threshold = st.number_input("Flag compensation-related EV declines of at least (%)", min_value=0.01,
                                max_value=99.99, value=None, key=token+"-threshold")
    if threshold is None:
        return
    threshold = Fraction(str(threshold)) / 100
    results = {n: eligible[n][1] for n in names}
    rows = []
    for name, row in results.items():
        first = row.first(threshold)
        trigger = ("Continuing unknown" if row.ongoing is None else
                   "Continuing only" if row.ongoing >= threshold else "Not reached")
        if first:
            trigger = f"Year {first}"
        rows.append((name, row.price(0), row.price(row.temporary[0]), row.price(row.temporary[-1]),
                     row.price(row.ongoing), _pct(row.ongoing), trigger))
    st.html(view._wrap(view._table("Enterprise value by compensation duration",
                                  ("Holding", "Saved", "One year", "Through forecast", "Continuing",
                                   "Continuing decline", "First tested crossing"), rows)))
    st.caption("Temporary costs start in year one and end after the stated number of years. Through forecast "
               "uses each model’s final explicit year and restores the original terminal margin. Continuing "
               "includes the entire terminal period. Crossings use unrounded values.")
    if any(row.ongoing is None for row in results.values()):
        st.caption("A zero or negative margin can produce temporary shortfalls. If it continues indefinitely, "
                   "terminal cash is nonpositive and the continuing value is withheld.")
    _exposure(st, results, values, threshold)
    chosen = st.selectbox("Trace the cost year by year", names, key=_scope(token, names))
    row = results[chosen]
    costs = []
    for i, drop in enumerate((*row.temporary, row.ongoing)):
        if drop is None:
            costs.append(("Terminal period", "—", "Unpriced", "—", "Unknown"))
            continue
        added = drop - (row.temporary[i-1] if i else 0)
        costs.append((str(i+1) if i < len(row.temporary) else "Terminal period",
                      scenario_dollars(_decimal(added*row.original)), row.price(drop),
                      _pct(drop), "Yes" if drop >= threshold else "No"))
    st.html(view._wrap(view._table(f"Present cost for {chosen}",
                                  ("Added period", "Cost added today", "Remaining EV", "Total decline", "Flagged"),
                                  costs)))
