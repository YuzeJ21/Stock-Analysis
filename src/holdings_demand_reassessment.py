"""Carry a reviewed subset of a saved shock through changed plans at one current close."""
from dataclasses import replace

from src import holdings_demand_history as history, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_event_revisions import Comparison, _explain
from src.holdings_event_valuation import scenario_path
from src.holdings_exit_funding import funding
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_scenarios import scenario_dollars, scenario_weight


def _comparison(line, shock, company, entry, records):
    base, later, replay = entry
    latest = later[-1] if later else base.plan
    original = next((p for p in records if p.identity == line.identity and journal.reference(p) == line.plan), None)
    if not original or not original.operating or not latest.operating:
        raise ValueError("Missing original or latest operating assumptions.")
    changes = []
    for plan in (original, latest):
        if plan == base.plan:
            current = base
        else:
            current, issue = replay(plan)
            if not current:
                raise ValueError(issue or "Recheck this plan.")
        if current.plan != plan or current.current != base.current:
            raise ValueError("Need the same issuer, current price and annual filing.")
        changes.append(current)
    old, new = changes
    if (old.end, old.remaining) != (new.end, new.remaining):
        raise ValueError("Different exit dates or remaining fiscal periods. Set up a fresh scenario.")
    last = company.latest
    prior = last if last.accepted_at == _utc_timestamp(line.accepted) else next(
        (report for _, report, _ in company.reports if report and report.accepted_at == _utc_timestamp(line.accepted)), None)
    if (not prior or prior.identity != line.identity or prior.accepted_at > last.accepted_at
            or history.evidence(old, prior) != line.filing):
        raise ValueError("The original filing or earnings basis cannot be matched. Review the sources again.")
    before, after = (scenario_path(c, shock, steps=(0, 100)) for c in changes)
    return Comparison(old, new, before, after), prior


def _cash(line, pair):
    if line.margin is None:
        return "Unknown", "—", "—"
    a, b = (funding(path[100], line.margin, line.spending).remaining for path in (pair.before, pair.after))
    state = ("New gap" if a >= 0 > b else "Gap closed" if a < 0 <= b else
             "Still short" if b < 0 else "Covered")
    return state, scenario_dollars(a, signed=True), scenario_dollars(b, signed=True)


def _review_row(st, line, pair, old, last, token):
    name = line.ticker
    st.text(f"{name} · Fixed exit {pair.original.end}", width="stretch")
    for label, change in (("Saved scenario", pair.original), ("Latest plan", pair.revised)):
        p = change.plan
        sales, margin, shares = p.operating
        st.text(f"{label} · {p.saved_at} · USD {sales:,}M sales · {margin:,}% margin · {shares:,}M shares · "
                f"{p.rate:,}% annual price change · {p.low:,}× to {p.high:,}×", width="stretch")
    for report in (old,) if old == last else (old, last):
        st.caption(f"10-Q · {report.period.end} · Accepted {report.accepted_at.isoformat()}")
        if url := getattr(report.period, "source_url", None):
            st.link_button(f"Inspect {name} filing · {report.period.end}", url, key=_scope(token, name, report.period.end))


def _preview(st, selected, pairs, cash, result, plan):
    values = stock_values(result["positions"])
    rows, effects = [], []
    for name in selected:
        pair = pairs[name]
        flags = pair.shortfalls(100)
        status, original, current = cash[name]
        rows.append((name, scenario_dollars(pair.before[100].eps), scenario_dollars(pair.after[100].eps),
                     _explain(flags), original, current, status))
        for before, after, gaps in zip(pair.before[100].cases, pair.after[100].cases, pair.cases(100), strict=True):
            effects.append((name, f"{before[0]:,f}× → {after[0]:,f}×",
                            *(f"{label} · {gap}" for label, gap in gaps)))
    fields = ("Holding", "Prior EPS", "Latest EPS", "Below both targets", "Prior cash ($M)", "Latest cash ($M)", "Funding")
    st.html(view._wrap(view._table("Demand scenario after plan review", fields, rows)))
    fields = ("Holding", "P/E", "Prior gap", "Business only", "Requirements only", "Both updated")
    st.html(view._wrap(view._table("Operating changes versus revised expectations", fields, effects)))

    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1])

    remaining = {k[0] for k in plan.identities} - set(selected)
    st.text(f"At {result['as_of']} stock weights · Compared {weight(selected)} · Linked outside review {weight(remaining)}\n"
            f"New spending shortfall · {weight([n for n in selected if cash[n][0] == 'New gap'])} · "
            f"Funding unknown within selection · {weight([n for n in selected if cash[n][0] == 'Unknown'])}",
            width="stretch")
    st.caption("Both plans use today's checked close and the same demand, cash margin and PP&E assumptions. "
               "Cash is operating cash flow after PP&E. Business only changes exit sales, margin and shares. "
               "Requirements only changes the annual price assumption and exit multiples.")


def reassess(st, root, profile, now, result, companies, available, plan, records, item, earlier, revision):
    if item.close > result["as_of"]:
        return
    eligible = [line for line in item.items if line.identity in available]
    if not any(available[line.identity][1] or line.accepted != companies[line.identity].latest.accepted_at.isoformat()
               or journal.reference(available[line.identity][0].plan) != line.plan for line in eligible):
        return
    token = _scope("reassess", profile.revision, item, revision)
    if not st.checkbox("Reassess this shock against the latest plans", key=token+"-review"):
        return
    st.caption("Recheck the original filings and latest plans. Select only companies where the original demand "
               "and cash assumptions still apply. Unselected companies will be absent from the new version.")
    pairs, cash, changed, chosen = {}, {}, set(), {}
    for line in eligible:
        key, name = line.identity, line.ticker
        company = companies[key]
        try:
            pair, prior = _comparison(line, item.shock(line), company, available[key], records)
            cash[name] = _cash(line, pair)
        except ValueError as exc:
            st.caption(f"{name} · {exc}")
            continue
        pairs[name] = pair
        chosen[key] = (pair.revised,)
        if pair.original.plan != pair.revised.plan or prior != company.latest:
            changed.add(name)
        _review_row(st, line, pair, prior, company.latest, token)
    if not changed:
        st.caption("No rechecked company has a new comparable plan or filing.")
        return
    monitor = _monitor_revision(st)
    ticket = _scope(token, result["as_of"], monitor,
                    [(key, entry[0].plan, history.evidence(entry[0], companies[key].latest),
                      entry[0].current["price"]) for key, entry in chosen.items()])
    selected = st.multiselect("My assumptions still apply to", list(pairs), key=ticket+"-use")
    if not selected:
        return
    _preview(st, selected, pairs, cash, result, plan)
    if not changed.intersection(selected):
        st.caption("Include a changed company to keep a new version.")
        return
    shocks = {i.identity: item.shock(i) for i in item.items if i.ticker in selected}
    budgets = {i.ticker: (i.margin, i.spending) for i in item.items if i.ticker in selected}
    draft = history.draft(plan, result["as_of"], (shocks, budgets), chosen, companies, now)
    version = history.Reassessment(**vars(draft), parent=journal.reference(item))
    if any(replace(r, saved_at=version.saved_at) == version for r in earlier):
        st.caption("This reviewed version is already saved.")
        return
    key = _scope(ticket, version.items)
    confirmed = st.checkbox("I checked these plans and want to keep a separate version", key=key+"-accept")
    if st.button("Keep reassessed scenario", key=key+"-save", disabled=not confirmed) and confirmed:
        try:
            history.save(root, version, profile.revision, monitor, revision)
        except (ValueError, OSError, RecursionError):
            st.warning("Could not verify the new version. Recheck the scenario, holdings, prices and plans.")
            return
        st.rerun()
