"""Reconcile a partial year's investment with the owner's saved FCFF margin assumption."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from math import isclose, isfinite

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_outcomes import _price, _sales
from src.holdings_interim_cash import review
from src.holdings_portfolio_valuation import _numbers
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices

_LOW, _HIGH = Decimal("-.50"), Decimal(".45")


@dataclass(frozen=True)
class Reconciliation:
    annual: Decimal
    adjusted: Decimal
    sales_left: Decimal
    required: Decimal

    @property
    def margin(self):
        return 100 * self.required / self.sales_left if self.sales_left > 0 else None


@dataclass(frozen=True)
class Scenario:
    difference: Decimal
    margin: Decimal
    temporary: float | None
    sustained: float | None


def aligned(case, cash):
    if cash is None or not case.year.reports:
        return False
    latest = case.year.reports[-1].period
    p = cash.period
    return (p.kind == "cumulative" and p.start == case.year.reports[0].period.start
            and (p.end, p.accession, p.source_url, p.currency, p.form)
            == (latest.end, latest.accession, latest.source_url, "USD", "10-Q")
            and case.year.filed > 0 and case.target > 0)


def reconcile(case, cash, adjustment):
    if not aligned(case, cash) or not adjustment.is_finite():
        raise ValueError("Check the fiscal window and the adjustment.")
    with localcontext() as ctx:
        ctx.prec = 60
        annual = case.target * Decimal(str(case.margin))
        adjusted = cash.remaining + adjustment
        return Reconciliation(annual, adjusted, case.target - case.year.filed, annual - adjusted)


def scenario(case, bridge, rate):
    """Hold all sales fixed. Change FCFF in year one only, then in year one and every later year."""
    if bridge.sales_left <= 0 or not rate.is_finite() or not _LOW <= rate / 100 <= _HIGH:
        raise ValueError("Need positive remaining sales and an assumed FCFF margin from −50% to 45%.")
    with localcontext() as ctx:
        ctx.prec = 60
        gap = bridge.sales_left * rate / 100 - bridge.required
        margin = Decimal(str(case.margin)) + gap / case.target
    if not _LOW <= margin <= _HIGH:
        return Scenario(gap, margin, None, None)
    sales = _sales(float(case.base), case.rates)[1:]
    old = _price(sales, case.margin, case.wacc, case.terminal).value
    if not isclose(case.value, old, rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError("The saved cash flows no longer reconcile.")
    if gap == 0:
        return Scenario(gap, margin, case.value, case.value)
    # Keeping the original terminal value also matters in a one-year model.
    temporary = case.value + sales[0] * float(gap / case.target) / (1 + case.wacc)
    sustained = _price(sales, float(margin), case.wacc, case.terminal).value
    if not isfinite(temporary) or not isfinite(sustained):
        raise ValueError("Check the scale of the model inputs.")
    return Scenario(gap, margin, temporary, sustained)


def _exposure(st, profile, context, scenarios):
    values, day = _prices(profile, context["checks"], context["now"])
    if not values:
        st.caption("Need checked closes for all confirmed holdings to calculate stock weights.")
        return
    groups = {"Below saved FCFF": [], "Meets or exceeds": [], "Untested": []}
    for name in values:
        row = scenarios.get(name)
        group = "Untested" if row is None else "Below saved FCFF" if row.difference < 0 else "Meets or exceeds"
        groups[group].append(name)
    rows = [(label, ", ".join(names) or "—", scenario_weight(stock_exposure(values, names)[1]))
            for label, names in groups.items()]
    st.html(view._wrap(view._table("Stock weights by modeled cash shortfall", ("Scenario", "Holding", "Weight"), rows)))
    st.caption(f"All confirmed stocks at the {day} close. Weights measure exposure to an assumption, "
               "not an expected portfolio return.")


def render(st, companies, available, context, profile, revision):
    st.caption("Compare cumulative operating cash less PP&E with the free cash flow to the firm (FCFF) "
               "assumed in each DCF. These measures differ. Enter your own net adjustment in USD to reconcile "
               "interest, taxes and other differences for the filed period. Enter zero only if you intend "
               "to use cash after PP&E as a proxy. All inputs stay in this session.")
    needs, rows, scenarios = [], [], {}
    for key, case in available.items():
        name = key[0]
        cash, _ = review(companies[key], context.get("snapshots", {}).get(key),
                         context["inventories"][key], context["now"])
        if not aligned(case, cash):
            st.caption(f"{name} · Need cumulative cash from the start of this model year through the last checked "
                       "quarter, with positive filed and planned sales.")
            continue
        token = _scope("cash-dcf", revision, key, case, cash)
        p = cash.period
        st.markdown(f"**{name} · {p.start} to {p.end}**")
        st.text(f"Filed · {cash.observation}\nSales from consecutive quarters · {view.exact_usd(case.year.filed)}\n"
                f"Saved {case.saved} · Year-one sales {view.exact_usd(case.target)} · "
                f"FCFF margin {view.pct(case.margin*100, signed=False)}", width="stretch")
        with st.expander(f"Check sales and investment filings · {name}"):
            st.link_button(f"{name} · Annual sales base", case.filing["source_url"], key=token+"-annual")
            for q in case.year.reports:
                st.link_button(f"{name} · Filed quarter · {q.period.end}", q.period.source_url, key=token+q.period.end)
        adjustment = st.number_input(f"{name} · Add to cash after PP&E for assumed FCFF (USD)", value=None,
                                     key=token+"-adjustment")
        if adjustment is None:
            continue
        try:
            bridge = reconcile(case, cash, _numbers(adjustment)[0])
            margin = view.pct(bridge.margin, signed=False) if bridge.margin is not None else "No positive sales left"
            needs.append((name, *(view.exact_usd(v) for v in (bridge.annual, bridge.adjusted, bridge.required,
                                                              bridge.sales_left)), margin))
            if bridge.sales_left <= 0:
                continue
            rate = st.number_input(f"{name} · My FCFF margin on remaining sales (%)", min_value=-50., max_value=45.,
                                   value=None, key=_scope(token, adjustment))
            if rate is None:
                continue
            row = scenario(case, bridge, _numbers(rate)[0])
        except (ArithmeticError, ValueError) as exc:
            st.warning(str(exc))
            continue
        scenarios[name] = row
        rows.append((name, view.exact_usd(row.difference, signed=True), view.pct(row.margin*100, signed=False),
                     view.money(case.value), view.money(row.temporary), view.money(row.sustained)))
    if needs:
        columns = ("Holding", "Year-one FCFF", "Assumed so far", "Still needed", "Sales left", "Margin required")
        st.html(view._wrap(view._table("Cash required to meet saved FCFF", columns, needs)))
        st.caption("Still needed equals the saved year-one sales target rounded to cents times its FCFF margin, "
                   "less your adjusted cash so far. Negative means the assumed cash already exceeds the target. "
                   "The required margin is calculated only on positive remaining sales.")
    if rows:
        columns = ("Holding", "FCFF vs target", "Year-one margin", "Saved EV", "Temporary EV", "Sustained EV")
        st.html(view._wrap(view._table("Enterprise value under alternative cash margins", columns, rows)))
        st.caption("Temporary changes only year-one FCFF. Sustained carries the resulting full-year margin through "
                   "all later years and the terminal value. Both keep unrounded sales paths, dates, growth and "
                   "discount rates fixed. EV is withheld outside the supported full-year margin of −50% to 45%.")
        if profile and profile.confirmed and not profile.unmatched:
            _exposure(st, profile, context, scenarios)
