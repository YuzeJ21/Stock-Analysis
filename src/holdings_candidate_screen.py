"""Compare explicitly chosen research candidates against one holding and a shared business risk."""
from decimal import Decimal

from src import holdings_candidate_criteria as store, holdings_research_priority as memory, holdings_review as view
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_values
from src.holdings_drivers import reviewed_business_groups
from src.holdings_scenarios import _hold, _scenario_key, scenario_weight


def _preferences(st, root, profile, now, prefix):
    try:
        saved, revision = store.latest(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify your research criteria. The individual comparisons remain available.")
        return
    token = _scope(prefix, revision)
    st.caption("Enter the minimum difference in percentage points between a candidate and the holding. "
               "Zero requires at least a tie. A negative value permits a shortfall. Leave unused measures blank.")
    inputs = []
    for i, metric in enumerate(memory.METRICS):
        inputs.append(st.text_input(f"Minimum gap · {metric}", value=saved.minimums[i] if saved else "",
                                    key=token+str(i), max_chars=10).strip())
    cap = st.text_input("Maximum shared exposure (% of stock value, optional)", value=saved.cap if saved else "",
                        key=token+"-cap", max_chars=6).strip()
    if not any(inputs):
        return
    try:
        criteria = store.Criteria(tuple(inputs), cap, now.isoformat())
    except ValueError:
        st.caption("Use plain numbers with at most two decimal places and an exposure limit from 0 to 100.")
        return
    if saved and (saved.minimums, saved.cap) == (criteria.minimums, cap):
        st.caption(f"Saved criteria · {saved.saved_at[:10]} UTC")
    elif st.button("Save these criteria privately", key=_scope(token, tuple(inputs), cap)):
        try:
            store.save(root, profile.revision, revision, tuple(inputs), cap)
        except (ValueError, RecursionError, OSError):
            st.warning("Check the latest holdings and criteria before saving again.")
            return
        st.rerun()
    else:
        st.caption("Unsaved criteria. Saving keeps the thresholds only. Companies and scenarios remain temporary.")
    return criteria


def comparison(key, record, holding, incumbent, criteria, sources):
    comparable, issue = memory.comparable(record, incumbent)
    pair = None
    if comparable:
        try:
            pair = memory.basis(key, record.statement), memory.basis(holding, incumbent.statement)
        except (ValueError, AttributeError, TypeError):
            issue = "Check filing links and values."
    if pair:
        for statement in pair:
            sources[statement.key] = statement
    tests = criteria.compare(pair)
    below = [metric for metric, (value, low) in tests.items() if value is not None and value < low]
    missing = [metric for metric, (value, _) in tests.items() if value is None]
    result = "Below minimum" if below else "Unknown" if missing else "Meets criteria"
    cells = [view.pct(value, unit=" pp") if value is not None else "—" for value, _ in tests.values()]
    notes = [issue] if not pair else (["Below · " + ", ".join(below)] if below else []) + (
        ["Missing · " + ", ".join(missing)] if missing else [])
    return pair, (result, *cells, " · ".join(notes) or "—")


def show_sources(st, sources, token):
    if sources:
        with st.expander("Inspect the filings behind these differences"):
            for name, item in sources.items():
                st.caption(f"{item.ticker} · {item.form} · {item.definition} · Accepted {item.accepted} UTC")
                for start, end, url in ((item.prior_start, item.prior_end, item.prior_source),
                                        (item.start, item.end, item.source)):
                    st.link_button(f"{item.ticker} · {start} to {end}", url, key=_scope(token, name, end))


def _business(st, holding, incumbent, selected, criteria, token):
    rows, sources, outcomes, pairs = [], {}, {}, {}
    for key, record in selected.items():
        pair, cells = comparison(key, record, holding, incumbent, criteria, sources)
        pairs[key] = pair
        outcomes[key] = cells[0]
        rows.append((key[0], *cells))
    fields = ("Candidate", "Business test", *criteria.compare(None), "Review")
    st.html(view._wrap(view._table(f"Research criteria relative to {holding[0]}", fields, rows)))
    st.caption("Candidate minus holding using the same fiscal periods, forms, currency and revenue definition. "
               "Differences use the displayed precision. Missing figures cannot pass. This is a research filter.")
    show_sources(st, sources, token)
    return outcomes, pairs


def _risk(st, root, profile, checks, now, choices, summaries, holding, outcomes, cap, token, watchlist):
    if not choices or not summaries:
        st.caption("Shared exposure unknown. Review a shared business assumption and its disclosures first.")
        return
    if len(choices) > 1 and st.checkbox("Check several dependencies against the same limit", key=token+"-joint"):
        from src.holdings_candidate_limits import render_joint
        render_joint(st, root, profile, checks, now, choices, summaries, holding, outcomes, Decimal(cap), token,
                     watchlist)
        return
    n = st.selectbox("Which dependency could change the comparison?", range(len(choices)), index=None,
                     format_func=lambda i: f"{choices[i].event} · {choices[i].saved_at[:10]} UTC", key=token+"-group")
    if n is None:
        return
    group = choices[n]
    ids = tuple(p.identity for p in profile.positions)
    reviewed = reviewed_business_groups(st, root, profile, summaries, ids, now, prefix=token, exact=group,
                                        inputs=(holding, group, tuple(outcomes), cap),
                                        explanation="Review the current holdings' links. A candidate’s link remains "
                                        "hypothetical in both scenarios.")
    if reviewed != (group,):
        return
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if reason := _hold(result):
        st.caption(f"Shared exposure unknown. {reason}")
        return
    values = stock_values(result["positions"])
    members = {link.ticker for link in group.links}
    scope = _scenario_key(result, True, (token, group))
    fraction = st.number_input(f"Model replacing this percentage of {holding[0]} (%)", value=None, min_value=0.,
                               max_value=100., key=scope+"-fraction")
    if not fraction:
        return
    limit = Decimal(cap)
    (weight, current, low, high), condition = store.dependency(values, members, holding[0], Decimal(str(fraction)), limit)
    st.caption(f"At the {result['as_of']} close, {scenario_weight(weight)} of stock value moves from {holding[0]} "
               f"to one hypothetical candidate at a time. Current shared exposure · {scenario_weight(current)}. "
               f"Your limit · {cap}%. No candidate price or quantity is assumed.")
    rows = []
    for key, outcome in outcomes.items():
        choice = st.selectbox(f"Possible link for {key[0]}", ["Unknown", "Assume linked", "Assume unlinked"],
                              key=_scope(scope, key))
        exposure = {"Assume linked": high, "Assume unlinked": low}.get(choice)
        assessment = condition if exposure is None else ("Over limit" if exposure > limit else "Within limit")
        rows.append((key[0], outcome, choice, scenario_weight(low), scenario_weight(high), assessment))
    fields = ("Candidate", "Business test", "Scenario", "If unlinked", "If linked", "Shared exposure")
    st.html(view._wrap(view._table("Candidate research and dependency trade-offs", fields, rows)))
    st.caption("Only the selected holding’s weight changes to fund the scenario. Other holdings keep their "
               "weights. Thresholds use unrounded exposure. No link, position or transaction is recorded.")


def screen(st, root, profile, watchlist, selected, checks, now, prefix, choices, summaries):
    incumbents = [p.identity for p in profile.positions
                  if all(memory.eligible((key, p.identity), profile, watchlist) for key in selected)]
    if not incumbents or not selected:
        return
    from src.holdings_priority_inbox import render_priorities
    render_priorities(st, root, profile, watchlist, selected, now, prefix)
    scope = _scope(prefix, "criteria", tuple(selected))
    if st.checkbox("Which candidates cleared a sales target my holdings missed?", key=scope+"-annual"):
        from src.holdings_candidate_outcomes import render as compare_outcomes
        compare_outcomes(st, root, profile, watchlist, selected, checks, now, scope, summaries)
    if st.checkbox("How did candidates move when my portfolio fell short?", key=scope+"-shortfalls"):
        from src.holdings_candidate_shortfalls import render as render_shortfalls
        render_shortfalls(st, root, profile, [watchlist[key][0] for key in selected], checks, now, scope)
    if not st.checkbox("Check my research criteria against a holding", key=scope):
        return
    if len(incumbents) > 1 and st.checkbox("Compare one candidate with every holding", key=scope+"-all"):
        from src.holdings_candidate_references import render
        criteria = _preferences(st, root, profile, now, scope)
        if criteria:
            render(st, root, profile, watchlist, selected, checks, now, prefix, choices, summaries, criteria)
        return
    holding = st.selectbox("Holding to use as the reference", incumbents, index=None,
                           format_func=lambda k: k[0], key=scope+"-reference")
    if not holding:
        return
    criteria = _preferences(st, root, profile, now, scope)
    if not criteria:
        return
    incumbent = watchlist[holding][2]()
    token = _scope(scope, holding, incumbent.statement, criteria.minimums, criteria.cap,
                   tuple(r.statement for r in selected.values()))
    outcomes, pairs = _business(st, holding, incumbent, selected, criteria, token)
    from src.holdings_candidate_history import render as render_history
    render_history(st, {holding: incumbent, **selected}, [(key, holding) for key in selected], criteria, now, token,
                   root=root)
    if st.checkbox("What changed since my research priorities?", key=_scope(scope, holding, "changes")):
        from src.holdings_candidate_changes import render_changes
        render_changes(st, root, holding, pairs, criteria, now, token)
    if st.checkbox("Compare growth requirements across these companies", key=token+"-growth"):
        from src.holdings_candidate_growth import compare
        compare(st, watchlist, holding, incumbent, selected, outcomes, profile, checks, now, token)
    if criteria.cap:
        _risk(st, root, profile, checks, now, choices, summaries, holding, outcomes, criteria.cap, token, watchlist)
    with st.container(horizontal=True):
        for key in selected:
            pair = _scope("research-priority", prefix, key)
            st.button(f"Investigate {key[0]} vs {holding[0]}", key=_scope(token, key),
                      on_click=st.session_state.update, args=({prefix: key, pair: holding},))
