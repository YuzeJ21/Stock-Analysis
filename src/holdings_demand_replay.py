"""Compare one saved shock across two close dates while holding its operating case fixed."""
from dataclasses import replace

from src import holdings_demand_history as history, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_earnings_hurdle import _at_horizon, eps_gap_display
from src.holdings_event_valuation import scenario_path
from src.holdings_exit_funding import funding
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_portfolio_valuation import _multiple
from src.holdings_scenarios import scenario_dollars, scenario_weight


def _assumptions(st, item, plan):
    rows = []
    for line in item.items:
        cash = ("—", "—") if line.margin is None else (f"{line.margin}%", f"{line.spending:,}")
        rows.append((line.ticker, f"{line.exposed}%", str(line.flow), *cash))
    missing = set(plan.identities) - {i.identity for i in item.items}
    rows.extend((key[0], "—", "—", "—", "—") for key in sorted(missing))
    st.text(f"Demand change · {item.demand}% · Reference close {item.close}")
    fields = ("Holding", "Sales exposed", "Earnings per changed dollar (¢)", "Cash margin", "PP&E ($M)")
    st.html(view._wrap(view._table("Demand assumptions by holding", fields, rows)))
    st.caption("A dash means the complete set of inputs was unavailable. It never counts as zero.")


def _old_cases(item, line, change, check):
    """Use only the exact earlier quote still present in the checked history."""
    current = change.current
    price, = [value for day, value in check["closes"] if day == item.close]
    if (history.quote_ref(price) != line.quote or check.get("last_split") and check["last_split"] > item.close):
        raise ValueError("Recheck close or split history.")
    plan = change.plan

    def at(day):
        return _at_horizon(price, current["eps"], _iso_date(day), change.end, change.remaining,
                           plan.rate, plan.low, plan.high)[2]

    return at(item.close), at(current["price_date"])


def _status(case):
    label, gap = eps_gap_display(case[2], path=False)
    return f"{label} · {gap}"


def _current_change(item, line, available, companies, close):
    key = line.identity
    if key not in available or key not in companies:
        return None, "Current operating plan or filing unavailable."
    change, later, replay = available[key]
    if isinstance(item, history.Reassessment) and later and journal.reference(later[-1]) == line.plan:
        change, _ = replay(later[-1])
    if not change or journal.reference(change.plan) != line.plan:
        return None, "The operating plan changed. Review its inputs and exit before modeling again."
    if (item.close > close or change.current["price_date"] != close or change.plan.identity != key
            or history.evidence(change, companies[key].latest) != line.filing):
        return None, "Filing or exit changed. Recheck the business assumptions."
    return change, ""


def _replay(st, item, plan, result, companies, available, checks):
    close = result["as_of"]
    if item.close > close:
        st.caption("The checked close predates this scenario.")
        return
    values = stock_values(result["positions"])
    modeled, paired, then, now, funding_gaps, funded = (set() for _ in range(6))
    rows = []
    for line in item.items:
        key, name = line.identity, line.ticker
        change, issue = _current_change(item, line, available, companies, close)
        if issue:
            st.caption(f"{name} · {issue}")
            continue
        shifts = item.shock(line)
        try:
            point = scenario_path(change, shifts, steps=(100,))[100]
            cash = funding(point, line.margin, line.spending) if line.margin is not None else None
        except ValueError:
            st.caption(f"{name} · The saved inputs exceed the supported range.")
            continue
        modeled.add(name)
        if point.short == 2:
            now.add(name)
        if cash:
            funded.add(name)
            if cash.remaining < 0:
                funding_gaps.add(name)
        try:
            old, timed = _old_cases(item, line, change, checks[key])
            original = scenario_path(replace(change, updated=old), shifts, steps=(100,))[100]
            elapsed = scenario_path(replace(change, updated=timed), shifts, steps=(100,))[100]
        except (KeyError, TypeError, ValueError, OverflowError):
            st.caption(f"{name} · Earlier close missing, revised or incompatible. Showing current gaps only.")
            original = elapsed = None
        if original:
            paired.add(name)
            if original.short == 2:
                then.add(name)
        for index, case in enumerate(point.cases):
            rows.append((name, str(change.end), _multiple(case[0]), scenario_dollars(point.eps),
                         _status(original.cases[index]) if original else "—",
                         _status(elapsed.cases[index]) if elapsed else "—", _status(case),
                         scenario_dollars(cash.remaining, signed=True) if cash else "—"))
    if not rows:
        st.caption("No companies still match this scenario. The original assumptions are available above.")
        return
    fields = ("Holding", "Exit", "P/E", "Event EPS", "Saved close gap", "Time only", "Current gap", "After PP&E ($M)")
    st.html(view._wrap(view._table("Saved demand shock at the checked close", fields, rows)))
    st.caption(f"{item.close} → {close}. Time only keeps the earlier price and advances the date. "
               "The current gap then uses the latest checked price. Cash after PP&E stays fixed because "
               "the operating assumptions are unchanged. Near means within half a cent of the EPS target.")

    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1]) if names else "0.00%"

    linked = {k[0] for k in plan.identities}
    st.text(f"Current stock weights · Modeled {weight(modeled)} · Linked but unknown {weight(linked-modeled)}\n"
            f"Below both EPS targets now · {weight(now)} · Cash shortfall {weight(funding_gaps)} · "
            f"Cash coverage unknown {weight(linked-funded)}", width="stretch")
    if paired:
        new, recovered = (now & paired) - then, then - now
        st.text(f"Comparable at both closes · {weight(paired)} of all stocks at current weights\n"
                f"Newly below both · {weight(new)} · {', '.join(sorted(new)) or 'None'}\n"
                f"No longer below both · {weight(recovered)} · {', '.join(sorted(recovered)) or 'None'}",
                width="stretch")


def render_history(st, root, profile, now, result, companies, available, plan, checks, inputs, records, plans):
    try:
        rows, revision = history.load(root, now)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify the private scenario history. Temporary scenarios remain available.")
        return
    token = _scope("demand-replay", profile.revision, journal.reference(plan))
    earlier = [r for r in reversed(rows) if r.matches(plan)]
    if earlier:
        choice = st.selectbox("Replay an earlier demand change", range(len(earlier)), index=None,
                              format_func=lambda i: f"{earlier[i].demand}% · Saved {earlier[i].saved_at}",
                              key=_scope(token, revision))
        if choice is not None:
            from src.holdings_demand_reassessment import reassess
            item = earlier[choice]
            if isinstance(item, history.Reassessment):
                parent = next(r for r in rows if journal.reference(r) == item.parent)
                st.caption(f"Reviewed version of the scenario saved {parent.saved_at}.")
            _assumptions(st, item, plan)
            _replay(st, item, plan, result, companies, available, checks)
            from src.holdings_joint_demand import render_joint
            render_joint(st, item, plan, rows, plans, companies, available, result, token)
            reassess(st, root, profile, now, result, companies, available, plan, records, item, earlier, revision)
    if not inputs:
        st.caption("To save a new scenario, enter one demand change and complete at least one company's inputs.")
        return
    try:
        draft = history.draft(plan, result["as_of"], inputs, available, companies, now)
    except (ValueError, KeyError, TypeError):
        st.warning("Check the filing, close and demand inputs before saving.")
        return
    st.markdown("**Current inputs to save privately**")
    _assumptions(st, draft, plan)
    if any(replace(r, saved_at=draft.saved_at) == draft for r in earlier):
        st.caption("This scenario is already saved for this close.")
        return
    monitor = _monitor_revision(st)
    key = _scope(token, revision, monitor, draft.close, draft.demand, draft.items)
    st.caption("Keep complete assumptions and references to this event, plans, filings and close on this Mac. "
               "A later comparison needs the original quote in the checked price history. No positions are saved here.")
    confirmed = st.checkbox("I reviewed these inputs and missing companies", key=key+"-confirm")
    if st.button("Save demand scenario", key=key+"-save", disabled=not confirmed) and confirmed:
        try:
            history.save(root, draft, profile.revision, monitor, revision)
        except (ValueError, OSError, RecursionError):
            st.warning("Could not verify the save. Recheck the event, plans, prices and scenario history.")
            return
        st.rerun()
