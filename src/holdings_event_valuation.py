"""Operating assumptions for one saved cross-company event."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_earnings_hurdle import _operating_decimals, _plan_bound, eps_gap_display
from src.holdings_event_demand import Demand, render_demand
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_scenarios import _scenario_key, scenario_dollars, scenario_weight

_STEPS = (0, 25, 50, 75, 100)


@dataclass(frozen=True)
class Point:
    sales: Decimal
    margin: Decimal
    eps: Decimal
    cases: tuple

    @property
    def short(self):
        return sum(eps_gap_display(case[2], path=False)[0] == "Below" for case in self.cases)


def path(change, sales_pct, margin_pp, *, steps=_STEPS):
    """Apply fractions of each owner's two changes together, with fixed diluted shares."""
    return scenario_path(change, (sales_pct, margin_pp), steps=steps)


def scenario_path(change, shifts, *, steps=_STEPS):
    sales, margin, shares = _numbers(*change.plan.operating)
    if not isinstance(shifts, Demand):
        rate, shift = _numbers(*shifts)
        if rate <= -100:
            raise ValueError("Enter a sales change above −100% so the modeled margin has positive sales.")
    points = {}
    with localcontext() as ctx:
        ctx.prec = 60
        for step in steps:
            fraction = Decimal(step) / 100
            if isinstance(shifts, Demand):
                revenue, earnings, revised, *_ = shifts.project(sales, margin, fraction)
            else:
                earnings = None
                revenue = sales * (1 + rate * fraction / 100)
                revised = margin + shift * fraction
            _, eps, cases = _operating_decimals(change.updated, revenue, revised, shares, earnings=earnings)
            points[step] = Point(revenue, revised, eps, tuple(cases))
    return points


def _summarize(st, values, linked, paths):
    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1])

    missing = linked.difference(paths)
    st.caption(f"Linked to the event · {weight(linked)} of all stock value. Modeled · {weight(paths)} "
               f"({len(paths)} of {len(linked)} companies). Linked but unmodeled · {weight(missing)}. "
               "Each stock counts once at the checked close. Unmodeled companies are excluded from outcomes.")
    if not paths:
        return
    rows = []
    base = {name for name, points in paths.items() if points[0].short == 2}
    for step in _STEPS:
        below = {name for name, points in paths.items() if points[step].short == 2}
        newly = below - base
        recovered = base - below
        rows.append((f"{step}%", weight(below), weight(newly), ", ".join(sorted(newly)) or "—",
                     ", ".join(sorted(recovered)) or "—"))
    st.markdown("**Where would earnings fall short at both exit multiples?**")
    fields = ("Share of assumed changes", "Below both", "Newly below both", "Newly below", "No longer below both")
    st.html(view._wrap(view._table("Shared event exposure by scenario", fields, rows)))
    st.caption("0% uses the saved plan at the checked close. 100% applies your full changes. Each step compares "
               "with 0%. The weights describe exposure, not expected loss. These steps have no assigned probability.")


def _details(st, paths, available):
    if not paths:
        return
    rows = []
    for key, (change, _, _) in available.items():
        name = key[0]
        if name not in paths:
            continue
        start, end = paths[name][0], paths[name][100]
        for multiple, target, gap, _, _, required_margin in end.cases:
            state, amount = eps_gap_display(gap, path=False)
            rows.append((name, str(change.end), _multiple(multiple), scenario_dollars(target),
                         scenario_dollars(start.eps), scenario_dollars(end.eps), f"{state} · {amount}",
                         _plan_bound(required_margin, suffix="%")))
    fields = ("Holding", "Exit", "P/E", "EPS required", "Plan EPS", "Event EPS", "Event gap", "Margin needed")
    st.html(view._wrap(view._table("Exit earnings under the full event", fields, rows)))
    st.caption("Margin needed uses your revised sales and the saved diluted shares. Below means an EPS "
               "shortfall of at least half a cent. Different exit dates remain separate.")


def render_event_valuation(st, root, profile, now, result, companies, available, issues, checks, records, *,
                           context=None, review_sources=None):
    try:
        plans, _, _ = journal.load_tests(root, profile, now)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify private portfolio tests. Individual company plans remain available.")
        return
    plans = {ref: plan for ref, plan in plans.items() if not isinstance(plan, journal.Investigation)}
    if not plans:
        st.caption("Save an event under Test one event across holdings to check its effect on your operating plans.")
        return
    ref = st.selectbox("Shared event to model", list(reversed(plans)), key=_scope("event-prices", tuple(plans)),
                       format_func=lambda k: f"{plans[k].event} · Saved {plans[k].saved_at[:10]}")
    plan = plans[ref]
    if not set(plan.identities).issubset(companies):
        return
    st.text(f"{plan.event}\n{plan.question}", width="stretch")
    inputs = render_linked_plans(st, profile, result, companies, available, issues, plan.links, ref)
    if inputs and context and review_sources:
        from src.holdings_candidate_event_risk import render
        render(st, profile, stock_values(result["positions"]), {link.ticker for link in plan.links},
               available, inputs[0], context, review_sources, _scope(ref, profile.revision, result["as_of"]))
    if st.checkbox("Save or replay a demand scenario", key=_scope(profile.revision, ref, "saved-demand")):
        from src.holdings_demand_replay import render_history
        render_history(st, root, profile, now, result, companies, available, plan, checks, inputs, records, plans)


def render_linked_plans(st, profile, result, companies, available, issues, links, ref):
    """Use the same exit requirements for an explicit event or a reviewed business assumption."""
    st.caption("Use this event as a hypothetical change to each business at its own exit date. Enter 0 for no change. "
               "Blank inputs stay unknown. Shares and both price requirements stay fixed. No automatic saves.")
    values = stock_values(result["positions"])
    linked = {link.ticker for link in links}
    paths, changes, inputs = {}, {}, {}
    version = _scenario_key(result, True, (profile.revision, ref))
    shared = st.checkbox("Model one demand change through exposed sales", key=version+"-demand")
    if shared:
        version = _scope(version, "demand")
        st.caption("Your assumptions only. Apply the same demand change one for one to the affected share of "
                   "each company’s sales. Other sales stay fixed. Enter 20 for 20 cents of after-tax earnings "
                   "per dollar of changed sales, or a negative number for loss-making sales. "
                   "The model derives the new earnings margin.")
        demand = st.number_input("Demand change from plan (%)", value=None, min_value=-100., key=version+"-rate")
    for link in links:
        key, name = link.identity, link.ticker
        period = f"{link.start} to {link.end} · " if isinstance(link, journal.Link) else ""
        st.text(f"{name} · {link.role}\nOriginal test · {period}{link.test}", width="stretch")
        if key not in available:
            st.caption(issues[key])
            continue
        change = available[key][0]
        if not change.plan.operating:
            st.caption("No operating inputs on the pre-filing plan.")
            continue
        if isinstance(link, journal.Link) and _iso_date(link.end) > change.end:
            st.caption("The event quarter ends after this plan’s exit date.")
            continue
        report = companies[key].latest
        prefix = _scope(version, link, report.period.accession, report.accepted_at, change)
        sales, margin, shares = change.plan.operating
        st.caption(f"Plan saved {change.plan.saved_at} · Exit {change.end} · USD {sales:,}M sales · "
                   f"{margin:,}% earnings margin · {shares:,}M diluted shares")
        left, right = st.columns(2)
        if shared:
            share = left.number_input(f"{name} sales exposed (%)", value=None, min_value=0., max_value=100.,
                                      key=prefix+"-share")
            flow = right.number_input(f"{name} earnings per changed sales dollar (cents)", value=None,
                                      key=prefix+"-flow")
            if None in (demand, share, flow):
                continue
        else:
            rate = left.number_input(f"{name} sales change (%)", value=None, key=prefix+"-sales")
            shift = right.number_input(f"{name} margin change (pp)", value=None, key=prefix+"-margin")
            if rate is None or shift is None:
                continue
        try:
            shifts = Demand(demand, share, flow) if shared else (rate, shift)
            paths[name] = scenario_path(change, shifts)
            changes[key] = shifts
            inputs[name] = prefix, change.end
        except ValueError as exc:
            st.warning(f"{name} · {exc}")
            continue
        end = paths[name][100]
        st.text(f"Full event · USD {end.sales.normalize():,f}M sales · {end.margin:,.4f}% margin · "
                f"{paths[name][0].short} → {end.short} of 2 cases below target")
    if shared and paths:
        render_demand(st, changes, available, paths)
    _summarize(st, values, linked, paths)
    _details(st, paths, available)
    if paths:
        from src.holdings_event_limits import render_limits
        from src.holdings_event_revisions import compare_revisions
        from src.holdings_exit_funding import render_exit_funding
        cash = render_exit_funding(st, version, values, linked, paths, inputs, demand=changes if shared else None)
        render_limits(st, version, values, linked, available, changes)
        compare_revisions(st, version, values, linked, available, changes, paths, result["as_of"])
        if shared:
            return changes, cash or {}
