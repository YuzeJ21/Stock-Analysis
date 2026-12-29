"""Connect checked quarterly results to the owner's pre-filing annual earnings requirements."""
from functools import partial

from src import holdings_growth_review as growth
from src import holdings_review as view
from src.holdings_analytics import analyze_holdings
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_earnings_hurdle import (
    _operating_requirements, _plan_bound, _show_operating_changes, eps_gap_display,
)
from src.holdings_filing_valuation import _plans, filing_close, render_later_plans
from src.holdings_portfolio_valuation import _multiple
from src.holdings_scenarios import _hold, _scenario_key, scenario_dollars, scenario_weight


def _gap(change):
    """Count a shortfall once per issuer, even when both exit cases fall short."""
    if not change.plan.operating:
        return "No operating plan", False
    try:
        def outcomes(cases):
            _, _, rows = _operating_requirements(cases, *change.plan.operating)
            return tuple(eps_gap_display(r[2], path=False)[0] for r in rows)

        saved, current = outcomes(change.original), outcomes(change.updated)
    except ValueError:
        return "Outside supported range", False
    return f"{saved.count('Below')} → {current.count('Below')} of 2", current.count("Below") == 2


def _counterfactual(st, change, prefix):
    plan = change.plan
    st.markdown(f"**{plan.ticker} · What would the business need to earn by {change.end}?**")
    st.caption("Edit a temporary scenario for the exit year. The starting values come from your pre-filing plan "
               "when available. Use earnings attributable to diluted shares divided by revenue for the margin "
               "and weighted average diluted shares on the same split basis. No edits are saved.")
    start = plan.operating or (None, None, None)
    labels = ("Exit sales (USD millions)", "Exit earnings margin (%)", "Exit diluted shares (millions)")
    draft = tuple(col.number_input(label, value=float(v) if v is not None else None, key=f"{prefix}-what-if-{i}")
                  for i, (col, label, v) in enumerate(zip(st.columns(3), labels, start, strict=True)))
    if None in draft:
        return
    try:
        _, eps, cases = _operating_requirements(change.updated, *draft)
    except ValueError as exc:
        st.warning(str(exc))
        return
    rows = []
    for multiple, target, gap, _, sales, margin in cases:
        state, difference = eps_gap_display(gap, path=False)
        rows.append((_multiple(multiple), scenario_dollars(target), scenario_dollars(eps), state, difference,
                     _plan_bound(sales, "$"), _plan_bound(margin, suffix="%")))
    fields = ("Exit P/E", "EPS required", "My EPS", "Result", "EPS gap", "Sales needed ($M)", "Margin needed")
    st.html(view._wrap(view._table("Business assumptions against current price", fields, rows)))
    st.caption("Each case uses the checked close and your saved annual price change. Sales needed holds your "
               "margin fixed. Margin needed holds sales fixed. Both keep your share count. Minimums round up.")
    if draft[1] <= 0:
        st.caption("A nonpositive margin cannot reach a positive EPS requirement at any positive sales level.")
    if plan.operating:
        _show_operating_changes(st, change.updated, plan.operating, draft, historical=True)


def operating_plans(result, companies, issuers, profile, now, records, *, checks, inventories, history, coverage):
    """Replay each pre-filing plan at the same verified close used in the portfolio."""
    positions = {(p["ticker"], p["sec_cik"]): p for p in result["positions"]}
    available, issues = {}, {}
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        report = companies[key].latest
        if not report or report.identity != key:
            issues[key] = "Check the latest 10-Q"
            continue
        if not filing_close(profile, result, report.accepted_at, now):
            issues[key] = "Need a verified close after SEC acceptance"
            continue
        before, later = _plans(records, key, report.accepted_at, now)
        if not before:
            issues[key] = "No plan saved before SEC acceptance"
            continue
        replay = partial(growth.compare_growth, issuer, saves=history.get(key, ()), inventory=inventories.get(key),
                         check=checks.get(key, {}), status=coverage.get(key), as_of=profile.as_of, now=now)
        change, issue = replay(before)
        if not change:
            issues[key] = issue
        elif (change.current["price_date"], change.current["price"]) != (result["as_of"], positions[key]["close"]):
            issues[key] = "Check valuation and portfolio closing prices"
        else:
            available[key] = change, later, replay
    return available, issues


def render_business_prices(st, companies, selected, issuers, profile, root, now, *, checks, inventories,
                           history, coverage, context=None, review_sources=None, common=False):
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if reason := _hold(result):
        st.caption(f"Price comparison unavailable. {reason} Business results remain available.")
        return
    if set(companies) != {(p["ticker"], p["sec_cik"]) for p in result["positions"]} or selected not in companies:
        return
    try:
        records, _ = growth.saved_hurdles(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify private valuation history. Business results remain available.")
        return
    available, issues = operating_plans(result, companies, issuers, profile, now, records, checks=checks,
                                       inventories=inventories, history=history, coverage=coverage)

    rows, below = [], set()
    for key, company in companies.items():
        end = company.latest.period.end if company.latest else "—"
        sales, margin, _ = company.trends()
        if key in issues:
            rows.append((key[0], end, sales, margin, "—", issues[key], "—"))
            continue
        change = available[key][0]
        gap, short = _gap(change)
        if short:
            below.add(key[0])
        rows.append((key[0], end, sales, margin, change.end, change.comparison, gap))
    values = stock_values(result["positions"])
    covered = stock_exposure(values, {k[0] for k in available})[1]
    st.markdown(f"**Business results and price requirements · {result['as_of']} close**")
    st.caption(f"{len(available)} of {len(companies)} plans checked · {scenario_weight(covered)} of all stock value. "
               "Quarterly sales and operating margin are year over year. Annual EPS growth is compared with the "
               "last plan saved strictly before each 10-Q's SEC acceptance. Results may have been public earlier.")
    fields = ("Holding", "10-Q end", "Sales", "Margin Δ", "Exit", "Required EPS growth", "Cases below target")
    st.html(view._wrap(view._table("Business results and price requirements", fields, rows)))
    st.caption("Cases below target counts how often your original modeled EPS falls short by at least half a cent "
               "across the two exit multiples, at saving → now. A quarterly change alone cannot explain the gap.")
    if below:
        weight = scenario_weight(stock_exposure(values, below)[1])
        st.text(f"{', '.join(sorted(below))} · {weight} of all stock value falls short at both multiples "
                "under the original operating assumptions. Which input would have to change?", width="stretch")
    if available and context and (common or st.checkbox("Can the same sales path support both valuations?",
                                                       key="hp-business-common-sales-"+profile.revision)):
        from src.holdings_common_sales import render_paths
        render_paths(st, companies, available, issues, values, history, context, root, profile, review_sources,
                     preferred=selected[0])
    if len(companies) > 1 and st.checkbox("Stress operating plans with one shared event",
                                         key="hp-business-event-"+profile.revision):
        from src.holdings_event_valuation import render_event_valuation
        render_event_valuation(st, root, profile, now, result, companies, available, issues, checks, records,
                               context=context, review_sources=review_sources)
    if selected not in available:
        st.caption(f"{selected[0]} · {issues[selected]}. Save new plans in Valuation for future quarters.")
        return
    original, later, replay = available[selected]
    report = companies[selected].latest
    prefix = "hp-business-price-" + _scenario_key(result, True, (profile.revision, selected, report.period.accession,
                                                                report.accepted_at, original, later))
    _counterfactual(st, original, prefix)
    if original.plan.operating and st.checkbox("What sales are still needed this fiscal year?",
                                              key=prefix+"-remaining"):
        from src.holdings_remaining_sales import render_remaining_sales
        issuer = next(i for i in issuers if (i.ticker, i.sec_cik) == selected)
        render_remaining_sales(st, original, companies[selected], issuer, history[selected],
                               inventories[selected], profile.revision, now, prefix, root)
    with st.expander(f"{selected[0]} · Explain changes since the original plan"):
        st.caption(f"10-Q accepted {report.accepted_at:%Y-%m-%d %H:%M:%S} UTC · Later plans remain separate.")
        growth._growth_table(st, {selected: original}, values, prefix=prefix)
        render_later_plans(st, original, later, replay, values, prefix=prefix)
