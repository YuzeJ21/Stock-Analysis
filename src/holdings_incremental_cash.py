"""Explain cash growth across comparable filing windows without pooling company dollar amounts."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices

OPEN = "How much of sales growth reached operating profit and cash?"
TITLE = "Profit and cash per additional sales dollar"
DETAIL = "From sales growth to cash after spending"
WEIGHTS = "Portfolio exposure to cash conversion"
STATES = ("More sales, less cash", "More sales, cash flat or higher", "Sales flat or lower", "Unmeasured")


@dataclass(frozen=True)
class Figures:
    sales: Fraction
    profit: Fraction | None
    operations: Fraction
    spending: Fraction

    @property
    def cash(self):
        return self.operations - self.spending


@dataclass(frozen=True)
class Growth:
    prior: Figures
    current: Figures

    @property
    def sales(self):
        return self.current.sales - self.prior.sales

    @property
    def cash(self):
        return self.current.cash - self.prior.cash

    @property
    def profit(self):
        if self.current.profit is not None and self.prior.profit is not None:
            return self.current.profit - self.prior.profit

    @property
    def state(self):
        if self.sales <= 0:
            return STATES[2]
        return STATES[0] if self.cash < 0 else STATES[1]

    @property
    def shortfall(self):
        return self.prior.cash*self.current.sales/self.prior.sales - self.current.cash

    def contributions(self):
        a, b = self.prior, self.current
        operations = b.operations-a.operations
        if self.profit is None:
            yield "Change in operating cash", operations
        else:
            sales_effect = a.profit*self.sales/a.sales
            yield "Sales at prior operating margin", sales_effect
            yield "Change in operating margin at current sales", self.profit-sales_effect
            yield "Change in operating cash less operating profit", operations-self.profit
        yield "Lower spending adds cash, higher spending uses cash", a.spending-b.spending

    def ratio(self, amount):
        return _percent(amount/self.sales) if self.sales > 0 and amount is not None else "—"


def compare(prior, current, blocked):
    """Periods must already have a verified, like-for-like operating cash and PP&E pair."""
    if "revenue" in blocked:
        return
    periods = prior.period, current.period
    revenue = [p.facts.get("revenue") for p in periods]
    if (not all(revenue) or revenue[0].definition != revenue[1].definition or revenue[0].definition[1] == "SalesRevenueGoodsNet"
            or min(r.value for r in revenue) <= 0):
        return
    income = [p.facts.get("operating_income") for p in periods]
    matched = ("operating_income" not in blocked and all(income) and income[0].definition == income[1].definition)
    return Growth(*(Figures(Fraction(str(r.value)), Fraction(str(i.value)) if matched else None,
                            Fraction(year.operations), Fraction(year.spending))
                    for r, i, year in zip(revenue, income, (prior, current), strict=True)))


def _signed(value):
    return _money(value, True) if value is not None else "—"


def render(st, profile, context, cases, selected):
    rows = []
    groups = {state: [] for state in STATES}
    for position in profile.positions:
        key = position.identity
        pair = cases.get(key)
        if pair:
            end, growth = pair
            groups[growth.state].append(key[0])
            rows.append((key[0], end, _signed(growth.sales), _signed(growth.profit), _signed(growth.cash),
                         growth.ratio(growth.profit), growth.ratio(growth.cash)))
        else:
            rows.append((key[0], *("—",)*6))
            groups["Unmeasured"].append(key[0])
    fields = ("Stock", "Period end", "Sales Δ", "Profit Δ", "Cash Δ", "Profit Δ / sales Δ", "Cash Δ / sales Δ")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Changes are against the same period a year earlier. The last two columns divide the change in "
               "operating profit or cash after PP&E by the increase in sales. Flat or falling sales have no ratio. "
               "Small sales increases can produce large ratios. A missing operating profit comparison leaves cash intact.")
    if not cases:
        return
    values, day = _prices(profile, context["checks"], context["now"])
    rows = [(state, ", ".join(names) or "—", scenario_weight(stock_exposure(values, names)[1]) if values else "—")
            for state, names in groups.items()]
    st.html(view._wrap(view._table(WEIGHTS, ("Outcome", "Holdings", "Stock weight"), rows)))
    st.caption((f"All confirmed stocks at the {day} close." if values else "Weights need verified common closes.")+
               " Company periods may differ. Dollar changes are shown separately for each business.")
    if selected not in cases:
        st.caption("Select a measured holding to reconcile the change in cash.")
        return
    end, case = cases[selected]
    a, b = case.prior, case.current
    st.text(f"{selected[0]} · Through {end} · Cash after PP&E {_money(a.cash)} → {_money(b.cash)}", width="stretch")
    bridge = [(label, _signed(value), case.ratio(value)) for label, value in case.contributions()]
    bridge.append(("Change in cash after PP&E", _signed(case.cash), case.ratio(case.cash)))
    st.html(view._wrap(view._table(DETAIL, ("Component", "USD effect", "Per additional sales dollar"), bridge)))
    if case.profit is not None:
        st.caption("Operating cash less operating profit is a residual. Check taxes, noncash items and working "
                   "capital in the filings before attributing it to a cause.")
    if case.shortfall > 0:
        st.text("Additional operating cash needed at current spending to restore the prior cash margin · "
                + _money(case.shortfall), width="stretch")
        if case.shortfall > b.spending:
            st.caption("Even zero spending would leave cash below that margin at current operating cash.")
    else:
        st.caption("Cash after PP&E per sales dollar matched or exceeded the prior period.")
    with st.expander("Check the amounts behind cash conversion"):
        rows = [(name, _money(x.sales), _money(x.profit) if x.profit is not None else "—", _money(x.operations),
                 _money(x.spending), _money(x.cash)) for name, x in (("Earlier", a), ("Current", b))]
        st.html(view._wrap(view._table("Cash conversion inputs",
                                      ("Period", "Sales", "Operating profit", "Operating cash", "PP&E", "Cash left"), rows)))


def annual(st, profile, context, available, selected):
    if not st.checkbox(OPEN, key=_scope("annual-conversion", profile.revision)):
        return
    cases = {}
    for key, item in available.items():
        if key in context.get("incomplete", ()) or item.growth_conflicts is None:
            continue
        result = compare(item.prior, item.current, item.growth_conflicts)
        if result:
            cases[key] = item.current.period.end, result
    render(st, profile, context, cases, selected)
