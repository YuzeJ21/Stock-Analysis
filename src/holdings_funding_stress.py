"""How much of a common operating cash decline can each spending plan absorb?"""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_drivers import reviewed_business_groups
from src.holdings_portfolio_valuation import _numbers
from src.holdings_scenarios import _hold, scenario_weight


@dataclass(frozen=True)
class Funding:
    plan: Decimal
    before: Decimal
    after: Decimal
    cushion: Decimal | None


def _stress(year, budget, decline):
    if budget is None or decline is None or year.operations <= 0:
        return None
    if not 0 <= decline <= 100 or budget < 0:
        raise ValueError("Use a cash decline from 0 to 100% and nonnegative spending.")
    with localcontext() as ctx:
        ctx.prec = 80
        before = year.operations - budget
        after = before - year.operations * decline / 100
        cushion = before * 100 / year.operations if before >= 0 else None
        return Funding(budget, before, after, cushion)


def _exposure(st, profile, checks, now, members, annual, outcomes):
    if not profile.confirmed or profile.unmatched:
        st.caption("Confirm holdings in Setup to see the stock weights.")
        return
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if issue := _hold(result):
        st.caption("Stock weights unavailable. " + issue)
        return
    values = stock_values(result["positions"])
    before = {k for k, test in outcomes.items() if test.before < 0}
    after = {k for k, test in outcomes.items() if test.after < 0}
    baseline = {k for k in members if k in annual and annual[k].cash < 0}
    groups = (
        ("In scope", members),
        ("Below spending in reported year", baseline),
        ("Annual evidence missing", members - annual.keys()),
        ("Below plan before decline", before),
        ("Below plan after decline", after),
        ("New shortfalls from decline", after - before),
        ("Scenario unknown", members - outcomes.keys()),
    )
    rows = [(label, ", ".join(sorted(k[0] for k in keys)) or "—",
             scenario_weight(stock_exposure(values, {k[0] for k in keys})[1])) for label, keys in groups]
    st.html(view._wrap(view._table("Stock exposure to funding shortfalls",
                                  ("Group", "Holdings", "Weight of all stocks"), rows)))
    st.caption(f"Closes on {result['as_of']} · Each stock counts once within each row. Rows overlap. "
               "Only known shortfalls enter the totals. Stock weights measure exposure, not expected losses.")


def render_funding(st, root, profile, summaries, available, checks, now):
    st.markdown("**Which spending plans could operating cash still cover?**")
    held = tuple(p.identity for p in profile.positions)
    annual = {k: case.current for k, case in available.items() if k in held}
    prefix = _scope("cash-coverage", profile.revision)
    groups = reviewed_business_groups(
        st, root, profile, summaries, held, now, prefix=prefix, inputs=annual,
        explanation="A shared link selects the companies to test. The size and direction of the shock are yours.")
    if groups is None:
        return
    members = {link.identity for g in groups for link in g.links} if groups else set(held)
    scope = _scope(prefix, groups, annual)
    st.caption(("Selected links · " if groups else "All holdings · ") + ", ".join(sorted(k[0] for k in members)))
    st.caption("Apply the same percentage decline to each positive annual operating cash figure. "
               "Years can end on different dates. Use the last reported PP&E spending or enter annual USD plans. "
               "The test excludes financing, cash reserves and other investments. Inputs stay in this session.")
    custom = st.checkbox("Enter my own annual spending plans", key=scope+"-custom")
    plans = {}
    for k in held:
        if k in members and (year := annual.get(k)) and year.operations > 0:
            plans[k] = year.spending
            if custom:
                raw = st.number_input(f"{k[0]} · Planned PP&E (USD)", value=None, min_value=0.,
                                      key=_scope(scope, k))
                try:
                    plans[k] = None if raw is None else _numbers(raw)[0]
                except ValueError as exc:
                    st.warning(str(exc))
                    return
    shock = st.number_input("Common operating cash decline (%)", min_value=0., max_value=100.,
                            value=None, key=scope+"-shock") if plans else None
    if plans and shock is None:
        st.caption("Enter a decline to compare funding gaps. Use zero to test spending plans alone.")
        return
    try:
        decline = _numbers(shock)[0] if plans else None
        outcomes = {k: _stress(annual[k], v, decline) for k, v in plans.items() if v is not None}
    except ValueError as exc:
        st.warning(str(exc))
        return
    rows = []
    for k in held:
        if k not in members:
            continue
        if not (year := annual.get(k)):
            rows.append((k[0], "—", "—", "—", "—", "—", "—", "Check annual filings"))
            continue
        base = (k[0], year.period.end, view.exact_usd(year.operations), view.exact_usd(year.spending))
        if not (test := outcomes.get(k)):
            reason = "No positive cash base" if year.operations <= 0 else "Enter spending"
            rows.append((*base, "—", "—", "—", reason))
            continue
        threshold = scenario_weight(test.cushion) if test.cushion is not None else "Already short"
        rows.append((*base, view.exact_usd(test.plan), view.exact_usd(test.before, signed=True),
                     view.exact_usd(test.after, signed=True), threshold))
    fields = ("Holding", "Year end", "Operating cash", "PP&E", "Plan", "Before", "After", "Decline to break-even")
    st.html(view._wrap(view._table("Annual funding stress", fields, rows)))
    st.caption(f"{len(outcomes)} of {len(members)} tested · Before and after show USD left after planned spending. "
               "Zero covers the plan exactly. Percentages are rounded after testing. A dash means unknown.")
    thresholds = {k: t.cushion for k, t in outcomes.items() if t.cushion is not None and t.plan > 0}
    if thresholds:
        first = min(thresholds.values())
        names = ", ".join(sorted(k[0] for k, limit in thresholds.items() if limit == first))
        st.text(f"Least room among covered positive plans · {names} · Break-even decline {scenario_weight(first)}")
    _exposure(st, profile, checks, now, members, annual, outcomes)
    with st.expander("Check the annual cash sources"):
        for k in held:
            if k in members and (year := annual.get(k)):
                p = year.period
                st.link_button(f"{k[0]} · {p.start} to {p.end} · 10-K filed {p.filed}", p.source_url,
                               key=_scope(scope, k, p.accession))
