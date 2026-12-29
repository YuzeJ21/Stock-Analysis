"""Use one operating path to inspect a saved DCF and the EPS required at two exit multiples."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from math import prod

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_progress import Progress, price, progress
from src.holdings_drivers import reviewed_business_groups
from src.holdings_earnings_hurdle import _operating_decimals, _plan_bound
from src.holdings_growth_review import GrowthChange
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_remaining_sales import _reported
from src.holdings_sales_progress import _sales_period, sales_base
from src.holdings_scenarios import scenario_dollars, scenario_rate, scenario_weight

_M = Decimal(1_000_000)


@dataclass(frozen=True)
class Hurdle:
    multiple: Decimal
    eps: Decimal
    sales: Decimal
    remaining: Decimal
    binding: str
    enterprise: float


@dataclass(frozen=True)
class Path:
    case: Progress
    change: GrowthChange
    first: Decimal
    factor: Decimal
    exit_sales: Decimal
    eps: Decimal
    hurdles: tuple[Hurdle, ...]

    @property
    def short(self):
        return sum(h.binding == "Earnings" for h in self.hurdles)


def compare(case, change):
    """All sales in USD except at the boundary of the operating model, which uses millions."""
    years = change.remaining
    if not 1 <= years <= len(case.rates):
        raise ValueError("The EPS exit must fall inside the explicit DCF sales path.")
    if not change.plan.operating or len(change.updated) != 2:
        raise ValueError("Need an operating plan with two exit multiples.")
    _, margin, shares = _numbers(*change.plan.operating)
    if case.margin <= 0 or margin <= 0:
        raise ValueError("A common sales minimum needs positive cash flow and earnings margins.")
    with localcontext() as ctx:
        ctx.prec = 60
        rates = _numbers(*case.rates)
        if any(r <= -1 for r in rates):
            raise ValueError("Check DCF sales growth.")
        # Use the same cents as the saved DCF progress view. A binary tail on the
        # applied growth rate must not raise an otherwise exact minimum by a cent.
        first = case.target
        if first <= 0:
            raise ValueError("Check the first year of the saved sales path.")
        factor = prod((1 + r for r in rates[1:years]), start=Decimal(1))
        exit_sales = first * factor
        _, eps, rows = _operating_decimals(change.updated, exit_sales / _M, margin, shares)
        hurdles = []
        for multiple, required, _, _, at_margin, _ in rows:
            sales = at_margin * _M / factor
            if not 0 < sales <= Decimal("1e20"):
                raise ValueError("The implied sales requirement is outside the supported range.")
            remainder = max(first, sales, case.year.filed) - case.year.filed
            binding = "Earnings" if sales > first else "DCF" if sales < first else "Equal"
            hurdles.append(Hurdle(multiple, required, sales, remainder, binding, price(case, remainder)))
        return Path(case, change, first, factor, exit_sales, eps, tuple(hurdles))


def reconcile(company, saves, change, context, state, revision):
    if not change.plan.operating:
        return None, "The earlier plan has no exit margin or diluted share count."
    case, issue = progress(company, saves, context, state, revision)
    if not case:
        return None, issue
    latest = saves[0]["context"]
    annual = _sales_period(latest)
    if (not annual or case.filing["accession"] != annual.accession or case.filing["source_url"] != annual.source_url
            or sales_base(latest, saves=saves, inventory=context["inventories"][company.key],
                          now=context["now"]) != case.base):
        return None, "Check the common annual filing and sales amount."
    try:
        year = _reported(change, company, annual, context["now"].date())
        if (year != case.year or company.latest != year.reports[-1]
                or _utc_timestamp(change.plan.saved_at) >= company.latest.accepted_at):
            return None, "Check the pre-filing plan and the latest quarterly sales."
        return compare(case, change), ""
    except ValueError as exc:
        return None, str(exc)
    except ArithmeticError:
        return None, "The common sales path is outside the supported range."


def _inspect(st, name, path, token):
    change, case = path.change, path.case
    year = case.year
    _, margin, shares = _numbers(*change.plan.operating)
    st.text(f"{name} · DCF saved {case.saved} · {case.known} of {len(year.reports)} quarters already filed\n"
            f"Cash flow margin {scenario_rate(100*case.margin)} · Discount rate {scenario_rate(100*case.wacc)} · "
            f"Terminal growth {scenario_rate(100*case.terminal)} · Saved enterprise value {scenario_dollars(case.value)}"
            f"\nEarnings plan saved {change.plan.saved_at} · Exit {change.end} · Earnings margin {margin}% · "
            f"{shares:,}M diluted shares · Annual price change {change.plan.rate}%", width="stretch")
    rates = " → ".join(scenario_rate(100*r) for r in case.rates[:change.remaining])
    st.text(f"Annual DCF growth through exit · {rates}\nAnnual base {view.exact_usd(case.base)} · "
            f"First year {scenario_dollars(path.first)} · Exit sales {scenario_dollars(path.exit_sales)} · "
            f"Exit EPS {scenario_dollars(path.eps)}\nFiled through {year.reports[-1].period.end} · "
            f"{view.exact_usd(year.filed)} · Assumed fiscal end {year.end}", width="stretch")
    rows = [(_multiple(h.multiple), scenario_dollars(h.eps), _plan_bound(h.sales, "$"), h.binding,
             _plan_bound(h.remaining, "$"), scenario_dollars(h.enterprise)) for h in path.hurdles]
    fields = ("Exit P/E", "Required EPS", "Year one for EPS", "Higher target", "Unfiled for both", "EV at minimum")
    st.html(view._wrap(view._table("One sales path for both models", fields, rows)))
    st.caption("Use the DCF view’s first-year target in cents. Unfiled sales are the higher first-year "
               "target less checked quarters, floored at zero. "
               "The last column reprices all DCF cash flows at that minimum, retaining later growth. "
               "This is enterprise value in USD. The exit P/E test uses earnings per share.")
    with st.container(horizontal=True):
        st.link_button(f"{name} · Shared 10-K · {case.filing['period_end']}", case.filing["source_url"],
                       key=token+"-annual")
        for report in year.reports:
            st.link_button(f"{name} · Shared 10-Q · {report.period.end}", report.period.source_url,
                           key=token+report.period.end)
    rest = st.number_input("Try remaining sales in both models (USD)", value=None, min_value=0., key=token+"-rest")
    if rest is None:
        return path.exit_sales
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            amount, = _numbers(rest)
            first = year.filed + amount
            exit_sales = first * path.factor
            eps = exit_sales * margin / (100 * shares * _M)
            enterprise = price(case, amount)
            rows = []
            for h in path.hurdles:
                outcome = ("Both met" if first >= max(path.first, h.sales) else "Only DCF" if first >= path.first
                           else "Only earnings" if first >= h.sales else "Neither met")
                rows.append((_multiple(h.multiple), scenario_dollars(exit_sales), scenario_dollars(eps),
                             scenario_dollars(h.eps), scenario_dollars(enterprise), outcome))
    except (ValueError, ArithmeticError):
        st.caption("Check the amount against the supported range.")
        return
    fields = ("P/E", "Exit sales", "Exit EPS", "Required EPS", "Enterprise value", "Targets")
    st.html(view._wrap(view._table("My sales scenario across both models", fields, rows)))
    return exit_sales


def render_paths(st, companies, available, issues, values, history, context, root, profile, review_sources,
                 *, preferred=None):
    keys = tuple(companies)
    token = _scope("sales-alignment", profile.revision, values, keys)
    if review_sources and len(keys) > 1 and st.checkbox("Focus on companies sharing a business assumption",
                                                      key=token+"-links"):
        summaries, _ = review_sources()
        groups = reviewed_business_groups(st, root, profile, summaries, keys, context["now"], prefix=token,
                                          inputs=(values, keys), explanation="Review the links to limit this comparison.")
        if not groups:
            st.caption("Choose and review a current link to see its companies.")
            return
        keys = tuple(k for k in keys if any(k in g.group[2] for g in groups))
    checked, rows = {}, []
    for k in keys:
        item, issue = (reconcile(companies[k], history.get(k, ()), available[k][0], context, st.session_state,
                                 profile.revision) if k in available else (None, issues.get(k, "No EPS plan")))
        if item:
            checked[k[0]] = item
            rows.append((k[0], str(item.change.end), scenario_dollars(item.eps),
                         *(_plan_bound(h.remaining, "$") for h in item.hurdles), f"{item.short} of 2"))
        else:
            rows.append((k[0], "—", "—", "—", "—", issue))
    fields = ("Holding", "Exit", "EPS on DCF path", "Needed · Low P/E", "Needed · High P/E", "EPS targets missed")
    st.html(view._wrap(view._table("DCF sales against earnings requirements", fields, rows)))
    st.caption("Use the latest verified DCF sales path with the earnings plan saved before each company’s "
               "latest 10-Q and the checked close above. Needed shows remaining first-year sales for both "
               "models, in USD. Misses compare the original DCF path with unrounded earnings requirements. "
               "Filed amounts may already exceed a target. Neither this comparison nor the DCF is a forecast score.")
    buckets = []
    for n, label in [(2, "Both missed"), (1, "One missed"), (0, "Neither missed"), (None, "Unknown")]:
        names = [k[0] for k in keys if (checked[k[0]].short if k[0] in checked else None) == n]
        buckets.append((label, ", ".join(names) or "None", scenario_weight(stock_exposure(values, names)[1])))
    st.html(view._wrap(view._table("Earnings gaps by stock weight", ("On DCF path", "Holdings", "All stocks"), buckets)))
    if checked:
        from src.holdings_valuation_rule_gaps import render_gaps
        scope = _scope(token, checked, keys, preferred)
        initial = 0 if preferred is None else list(checked).index(preferred) if preferred in checked else None
        if initial is None:
            st.caption(f"{preferred} · No common path in this selection. Choose another business explicitly.")
        name = st.selectbox("Inspect a common sales path", list(checked), index=initial, key=scope)
        render_gaps(st, root, profile, checked, keys, values, context, scope, review_sources, preferred=name or preferred)
        if name in checked:
            from src.holdings_cash_requirements import render_bridge
            token = _scope(scope, name)
            sales = _inspect(st, name, checked[name], token)
            if sales and "snapshots" in context:
                render_bridge(st, checked[name], context, profile.revision, token, sales)
