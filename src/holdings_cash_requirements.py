"""Bridge the cash flow and earnings margins at a common sales level."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_reinvestment as capital, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_drivers import checked_annual_drivers
from src.holdings_fundamentals import conflicting_facts
from src.holdings_portfolio_valuation import _numbers
from src.holdings_sales_progress import _inspection_conflicts
from src.holdings_scenarios import scenario_dollars, scenario_rate


@dataclass(frozen=True)
class Bridge:
    sales: Decimal
    earnings: Decimal
    fcff: Decimal
    operations: Decimal
    operations_pct: Decimal

    @property
    def conversion(self):
        return self.operations - self.earnings


def required(sales, earnings_pct, cash_pct, investment, interest):
    """Fixed capital investment and after-tax interest included in CFO are separate owner inputs."""
    if sales <= 0 or min(investment, interest) < 0:
        raise ValueError("Check positive sales and nonnegative investment and interest.")
    with localcontext() as ctx:
        ctx.prec = 80
        earnings = sales * earnings_pct / 100
        fcff = sales * cash_pct / 100
        operations = fcff + investment - interest
        rate = operations * 100 / sales
        if any(abs(x) > Decimal("1e20") for x in (sales, earnings, fcff, operations, rate)):
            raise ValueError("The cash requirement is outside the supported range.")
        return Bridge(sales, earnings, fcff, operations, rate)


def reference(year, item):
    with localcontext() as ctx:
        ctx.prec = 80
        revenue = Decimal(str(year.period.facts["revenue"].value))
        # Compare the cross-products before dividing, including when the margin repeats.
        difference = item.operations * revenue - year.operations * item.sales
        delta = difference / revenue
        return (year.operations * 100 / revenue, year.spending * 100 / revenue, item.operations - delta,
                delta, "Higher" if difference > 0 else "Lower" if difference < 0 else "Equal")


def matched_history(state, path, context, revision):
    key = path.change.plan.identity
    issuer = context["issuers"][key]
    source = context["snapshots"].get(key)
    inventory = context["inventories"].get(key)
    now = context["now"]
    if not source or key in context["incomplete"]:
        return None, "Need checked annual statements."
    series, issue = capital.compare(state, issuer, source, inventory, context["checks"].get(key, {}),
                                    context["coverage"].get(key), revision, now)
    if not series:
        return None, issue
    prior, current = series.prior.period, series.current.period
    base = path.case
    sales = [q.facts.get("revenue") for q in (prior, current)]
    if (not all(sales) or min(f.value for f in sales) <= 0 or sales[0].definition != sales[1].definition
            or sales[1].definition != base.year.reports[0].period.facts["revenue"].definition
            or sales[1].definition[1] == "SalesRevenueGoodsNet" or Decimal(str(sales[1].value)) != base.base
            or (current.end, current.accession, current.source_url) != (
                base.filing["period_end"], base.filing["accession"], base.filing["source_url"])):
        return None, "The cash history needs the same annual sales amount and definition as the DCF."
    conflicts = conflicting_facts(getattr(source, "retained", ()), inventory, (prior, current), now,
                                  annual_comparatives=True, independent_copies=True)
    inspected = checked_annual_drivers(state, issuer, path.change.current, inventory, revision, now)
    if (any(field == "revenue" for _, field in conflicts)
            or "revenue" in _inspection_conflicts(inspected, current)
            or "revenue" in _inspection_conflicts(inspected, prior, comparative_of=current)):
        return None, "Resolve the conflicting annual sales figures before comparing margins."
    return series, ""


def render_bridge(st, path, context, revision, token, exit_sales):
    if not st.checkbox("How much operating cash do these margins require?", key=token+"-cash"):
        return
    series, issue = matched_history(st.session_state, path, context, revision)
    scope = _scope(token, series, exit_sales)
    if issue:
        st.caption(f"Historical comparison unavailable. {issue} The scenario stays separate.")
    else:
        with st.container(horizontal=True):
            for year in (series.prior, series.current):
                q = year.period
                st.link_button(f"Cash evidence · {q.start} to {q.end} · 10-K", q.source_url, key=scope+q.end)
    _, earnings, _ = _numbers(*path.change.plan.operating)
    fcff = Decimal(str(path.case.margin)) * 100
    st.text(f"Exit {path.change.end} · Sales {scenario_dollars(exit_sales)} · Earnings margin {earnings}% · "
            f"Free cash flow to the firm (FCFF) margin {scenario_rate(fcff)}")
    st.caption("Use the remaining sales trial above if entered. Otherwise the saved DCF path applies. "
               "Use this bridge only when operating cash flow includes interest and adding it back after tax, "
               "less fixed investment, reconciles to FCFF. Leave blank if that basis does not fit the company. "
               "Enter both assumptions in USD for the exit year, including any explicit zeros.")
    budget = st.number_input("Net investment in fixed capital (USD)", min_value=0., value=None, key=scope+"-budget")
    interest = st.number_input("After-tax interest included in operating cash (USD)", min_value=0., value=None,
                               key=scope+"-interest")
    if budget is None or interest is None:
        return
    try:
        amount, add_back = _numbers(budget, interest)
        item = required(exit_sales, earnings, fcff, amount, add_back)
    except (ValueError, ArithmeticError):
        st.caption("Check the sales, spending and interest amounts.")
        return
    rows = [("Earnings under the EPS plan margin", scenario_dollars(item.earnings)),
            ("FCFF at the saved DCF margin", scenario_dollars(item.fcff)),
            ("Plus net fixed investment", scenario_dollars(amount)),
            ("Less after-tax interest", scenario_dollars(add_back)),
            ("Operating cash required", scenario_dollars(item.operations)),
            ("Operating cash less earnings", scenario_dollars(item.conversion, signed=True))]
    st.html(view._wrap(view._table("Exit cash requirements", ("Component", "USD"), rows)))
    st.text(f"Required operating cash margin · {scenario_rate(item.operations_pct)}")
    st.caption("The difference from earnings needs an explanation in working capital, noncash expenses "
               "or other adjustments. Check the earnings definition and cash flow statement before attributing it.")
    if not series:
        return
    rows = []
    for year in (series.prior, series.current):
        rate, spend, implied, gap, result = reference(year, item)
        rows.append((year.period.end, scenario_rate(rate), scenario_rate(spend), scenario_dollars(implied),
                     scenario_dollars(gap, signed=True), result))
    fields = ("Year", "Cash margin", "PP&E / sales", "Cash at exit sales", "Extra cash needed", "Required margin")
    st.html(view._wrap(view._table("Exit cash versus reported margins", fields, rows)))
    st.caption("Each row applies one reported operating cash margin to exit sales. A positive gap requires "
               "more cash than that year’s rate would generate. Reported PP&E purchases show spending intensity "
               "and may differ from net fixed investment.")
