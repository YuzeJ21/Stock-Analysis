"""How much simultaneous forecast outperformance is unavoidable on matching fiscal calendars?"""
from decimal import Decimal, localcontext
from itertools import combinations, product

from src import holdings_expectations as forecasts, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_drivers import reviewed_business_groups
from src.holdings_sales_coverage import coverage
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices


def options(case):
    """Every minimal subset of quarters whose upper bounds can close this company's shortfall."""
    missing = case.required - case.points
    if missing <= 0:
        return ((),)
    if case.highs is None:
        return None
    spare = [Decimal(e.high_usd) - Decimal(e.usd) for e in case.entries]
    choices = []
    for n in range(1, len(spare)+1):
        for subset in combinations(range(len(spare)), n):
            if sum(spare[i] for i in subset) >= missing and not any(set(c) <= set(subset) for c in choices):
                choices.append(subset)
    return tuple(choices)


def simultaneous(choices, periods, values):
    """Search only minimal supports. Adding a beat cannot reduce the peak in any quarter."""
    if not choices or not all(choices.values()) or not 1 <= periods <= 3:
        raise ValueError("Need attainable paths on the same remaining quarters.")
    names = tuple(choices)
    best = None
    # Three periods have at most three minimal supports. The personal list allows up to ten companies.
    with localcontext() as ctx:
        ctx.prec = 128
        for sample in product(*choices.values()):
            totals, counts = [0] * periods, [0] * periods
            for name, included in zip(names, sample, strict=True):
                for i in included:
                    totals[i] += values[name] if values else 1
                    counts[i] += 1
            grade = max(totals), max(counts), sum(counts)
            if best is None or grade < best[0]:
                best = grade, sample
    necessary = [set.intersection(*map(set, cases)) for cases in choices.values()]
    return tuple((tuple(n for n, part in zip(names, necessary, strict=True) if i in part),
                  tuple(n for n, part in zip(names, best[1], strict=True) if i in part)) for i in range(periods))


def _by_calendar(st, selected, values):
    grouped = {}
    for name, (case, choices) in selected.items():
        if choices and case.points < case.required:
            dates = tuple((e.start, e.end) for e in case.entries)
            grouped.setdefault(dates, {})[name] = choices
    compared = False
    for dates, choices in grouped.items():
        if len(choices) < 2:
            continue
        compared = True
        outcome = simultaneous(choices, len(dates), values)
        rows = []
        for (start, end), (forced, example) in zip(dates, outcome, strict=True):
            weight = scenario_weight(stock_exposure(values, example)[1]) if values else "—"
            rows.append((start, end, ", ".join(forced) or "None", ", ".join(example) or "None", len(example), weight))
        if values:
            bound = max(stock_exposure(values, names)[1] for _, names in outcome)
            text = f"Minimum peak share of current stock value · {scenario_weight(bound)}"
        else:
            text = f"Minimum peak count · {max(len(names) for _, names in outcome)}"
        st.text(f"{', '.join(choices)} · Holdings beating estimates in the same quarter\n{text}", width="stretch")
        fields = ("Start", "End", "Required on this date", "One feasible example", "Count", "Stock weight")
        st.html(view._wrap(view._table(f"Overlap through {dates[-1][1]} from {dates[0][0]}", fields, rows)))
    if not compared:
        st.caption("Need two companies with the same remaining quarter dates and attainable targets above estimates.")
    else:
        st.caption("Each annual target must be met inside the stated ranges. Required on this date lists holdings "
                   "that must beat even if every other quarter reaches its high. "
                   "The example minimizes the peak stock weight beating estimates, or the peak count when weights "
                   "are unavailable. A different combination may tie. Only matching calendars are combined.")


def _linked(st, ordered, selected, values, groups):
    rows = []
    sets = [(f"#{i} · {group.event}", {link.ticker for link in group.links}) for i, group in enumerate(groups, 1)]
    if sets:
        sets.append(("Selected links counted once", set().union(*(names for _, names in sets))))
    else:
        sets = [("All holdings", set(ordered))]

    def show(names):
        return scenario_weight(stock_exposure(values, names)[1]) if values else str(len(names))

    for label, members in sets:
        need = {n for n in members if n in selected and selected[n][0].points < selected[n][0].required}
        impossible = {n for n in need if selected[n][1] == ()}
        partial = {n for n in need if selected[n][1] is None}
        rows.append((label, show((members & selected.keys()) - need),
                     show(need - impossible - partial), show(impossible), show(partial), show(members - selected.keys())))
    fields = ("Scope", "Points suffice", "Beats needed", "Above all highs", "Gap but no full range", "Unknown")
    st.html(view._wrap(view._table("Annual targets by business dependency", fields, rows)))
    if groups:
        st.caption("Group rows can overlap. Each holding appears once in the combined row. Links describe "
                   "your current assumptions and do not establish a common cause.")
    return sets[-1][1]


def render_overlap(st, available, profile, root, context, review_sources):
    keys = tuple(p.identity for p in profile.positions)
    now = context["now"]
    try:
        entries, _ = forecasts.expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify the private forecast history.")
        return
    selected, reasons = {}, {}
    for key, model in available.items():
        try:
            case = coverage(model.year, entries, model.target, now)
        except ValueError as exc:
            reasons[key[0]] = str(exc)
            continue
        selected[key[0]] = case, options(case)
    values, day = _prices(profile, context["checks"], now)
    groups = ()
    if review_sources and st.checkbox("Check the overlap within shared business assumptions",
                                      key=_scope(profile.revision, "linked-coverage")):
        summaries, _ = review_sources()
        groups = reviewed_business_groups(
            st, root, profile, summaries, keys, now, prefix="hp-sales-overlap",
            inputs=(available, selected, reasons, values, day),
            explanation="Check the selected companies’ current roles and the disclosures supporting the links.")
        if not groups:
            if groups is not None:
                st.caption("Choose an assumption with current disclosures to compare its members.")
            return
    st.caption(f"Percent of all confirmed stocks at {day}." if values else
               "Counts only. Current weights require matching checked closes and split histories.")
    ordered = [key[0] for key in keys]
    members = _linked(st, ordered, selected, values, groups)
    rows, shown = [], {}
    for name in ordered:
        if name not in members:
            continue
        if name not in selected:
            rows.append((name, "—", "—", "—", reasons.get(name, "No verified DCF progress")))
            continue
        case, choices = shown[name] = selected[name]
        rows.append((name, case.entries[-1].end, view.exact_usd(case.required), view.exact_usd(case.points), case.finding))
    fields = ("Holding", "Fiscal end", "Required", "My remaining estimates", "Finding")
    st.html(view._wrap(view._table("Annual targets against remaining forecasts", fields, rows)))
    st.caption("A beat means strictly above your own estimate. Non-beating quarters may equal the estimate. "
               "Only your ranges constrain the combinations. Ended quarters awaiting results remain hypothetical. "
               "This comparison does not predict the likelihood of a result.")
    _by_calendar(st, shown, values)
    if not shown:
        return
    token = _scope("inspect-overlap", shown, groups, profile.revision)
    name = st.selectbox("Trace the estimates and filing dates", list(shown), index=None, key=token)
    if name in shown:
        from src.holdings_sales_coverage import render
        key = next(k for k in available if k[0] == name)
        model = available[key]
        st.text(f"{name} · DCF saved {model.saved} · Year-one sales {view.exact_usd(model.target)}")
        st.link_button(f"{name} · Annual filing", model.filing["source_url"], key=token+"-annual")
        for q in model.year.reports:
            st.link_button(f"{name} · 10-Q for {q.period.end}", q.period.source_url, key=token+q.period.end)
        render(st, root, model.year, model.target, now, _scope(token, name), model=model, entries=entries)
