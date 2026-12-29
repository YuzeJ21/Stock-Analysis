"""Set a portfolio question before results, revisit each original test and recall lessons privately."""
from datetime import timedelta

from src import holdings_portfolio_tests as journal
from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_hypothesis_store import load_hypotheses
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_scenarios import _hold, _scenario_key, render_linked_scenario, scenario_weight


def _source(st, root, held, prefix):
    try:
        rows, _ = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Saved assumptions unavailable. You can still define a new event.")
        return
    choices = {row.group: row for row in rows if held.issuperset(row.group[2])}
    available = {journal.reference(r): r for r in reversed(choices.values())}
    if prior := st.session_state.get(prefix+"-source"):
        if prior not in available:
            st.session_state.pop(prefix+"-source")
            st.warning("The saved assumption changed. Review its latest version before using it.")
    if available:
        ref = st.selectbox("Start from a saved assumption", [None, *available], key=prefix+"-source",
                           format_func=lambda k: (f"{available[k].event} · {available[k].saved_at[:10]} UTC"
                                                  if k else "New event"))
        return available.get(ref)


def _interval(st, name, now, prefix):
    left, right = st.columns(2)
    start = left.date_input(f"{name} quarter starts", value=None, key=prefix+"-begin")
    end = right.date_input(f"{name} quarter ends", value=None, min_value=now.date()+timedelta(days=1),
                           key=prefix+"-end")
    if start and end and not 70 <= (end-start).days <= 105:
        st.caption("Check the quarter dates. The end must be 70 to 105 days after the start.")
        return None, None
    return start, end


def _draft(st, root, profile, revision, now, prefix, *, proposal=None, context=None, pair=None):
    by_name = {p.ticker: p.identity for p in profile.positions}
    source = None if pair else proposal or _source(st, root, set(by_name.values()), prefix)
    cache = _monitor_revision(st) if proposal else None
    scope = _scope(prefix, source, cache)
    if source:
        event = source.event
        roles = {link.ticker: link.role for link in source.links}
        names = list(roles)
        if proposal:
            st.caption("Set new tests for the two companies. This saves your explanations and the earlier "
                       "filing observations. Neither original company review is marked complete.")
        else:
            st.text(f"{event} · Saved {source.saved_at} UTC\n{source.question}", width="stretch")
            st.caption("These are historical assumptions. Check the roles again and set new filing tests.")
    else:
        event = st.text_input("Shared business event", max_chars=240, key=scope+"-event").strip()
        names = ([e.ticker for e in pair.entries] if pair else
                 st.multiselect("Companies affected", list(by_name), key=scope+"-names"))
    if len(names) < 2:
        st.caption("Select at least two holdings. A customer and supplier can have opposite tests.")
        return
    names = sorted(names) if not source else names
    question = st.text_input("What would you want to know after results?", max_chars=240, key=scope+"-question").strip()
    st.caption("Choose an observation that would challenge each link. Use direct 10-Q periods. Annual filings "
               "and quarters inferred from annual totals cannot answer these tests.")
    shared = not pair and st.checkbox("Use the same fiscal dates for all companies", value=True, key=scope+"-common")
    if shared:
        common = _interval(st, "Shared", now, scope)
    links = []
    for name in names:
        key = by_name[name]
        tag = scope + "-" + key[1]
        if source:
            role = roles[name]
            st.text(f"{name} · {role}", width="stretch")
        else:
            role = st.text_input(f"How does the event affect {name}?", max_chars=240, key=tag+"-role").strip()
        conditions = journal.CONDITIONS
        if pair:
            from src.holdings_shared_wording import _metric
            row = next(e for e in pair.entries if e.ticker == name)
            start, end = _iso_date(row.start), _iso_date(row.end)
            conditions = tuple(c for c in conditions if c.startswith(_metric(row)))
        else:
            start, end = common if shared else _interval(st, name, now, tag)
        test = st.selectbox(f"What would challenge the {name} link?", conditions, index=None, key=tag+"-test")
        if test and role and start and end:
            try:
                links.append(journal.Link(*key, role, test, start.isoformat(), end.isoformat()))
            except ValueError:
                st.caption(f"Check the role and fiscal dates for {name}.")
    if not question or not event or len(links) != len(names):
        return
    last = max(_iso_date(link.end) for link in links)
    due = st.date_input("Review the group on (ET)", value=None, min_value=last+timedelta(days=1),
                        key=_scope(scope, last))
    if not due:
        return
    token = _scope(scope, revision, event, question, links, due)
    confirmed = st.checkbox("I checked each role, test and quarter", key=token+"-confirm")
    st.caption("The date adds a question to Daily research only. Tests are fixed at saving. No notifications.")
    if st.button("Save portfolio test", key=token+"-save", disabled=not confirmed) and confirmed:
        try:
            if proposal:
                plan = journal.save_follow_up(root, profile, revision, proposal, question, tuple(links),
                                              due.isoformat(), context, cache)
            else:
                plan = journal.save_plan(root, profile.revision, revision, event, question, tuple(links), due.isoformat(),
                                         source, pair=pair)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not save. Check for a duplicate, changed holdings, invalid text or changed dates.")
            return
        if not pair:
            st.session_state["hp-portfolio-focus"] = profile.revision, journal.reference(plan), None
        st.rerun()


def _shock(st, plan, profile, context, prefix):
    if not st.checkbox("Model this event across the portfolio", key=prefix+"-shock"):
        return
    result = analyze_holdings(profile.positions, context["checks"], today=context["now"].date(),
                              positions_as_of=profile.as_of)
    if reason := _hold(result):
        st.caption(reason)
        return
    names = {name for name, _ in plan.identities}
    weight = stock_exposure(stock_values(result["positions"]), names)[1]
    st.caption(f"{scenario_weight(weight)} of all stock value at {result['as_of']} closes · Each linked stock "
               "counts once. The assumed moves stay in this session and do not affect filing comparisons.")
    version = prefix + _scenario_key(result, True, profile.revision)
    render_linked_scenario(st, result, plan.identities, version, None)


def _review(st, plan, latest, root, profile, revision, context, focus, plans, split):
    ref = journal.reference(plan)
    prefix = _scope("portfolio-test", profile.revision, ref)
    if isinstance(plan, journal.Investigation):
        st.text(f"My explanation · {plan.event}\nAlternative · {plan.question}", width="stretch")
        with st.expander("Evidence I saw when I set this test"):
            st.caption("Historical filing observations at saving. The outcome below uses the current evidence.")
            for record in plan.opening:
                st.text(record, width="stretch")
    else:
        st.text(f"{plan.event}\n{plan.question}", width="stretch")
    st.caption(f"Saved {plan.saved_at[:19]} UTC · Review {plan.review_by} ET · The original company roles "
               "and dates remain fixed. A direction alone cannot establish the cause.")
    rows, readings, open_names = [], {}, []
    links = {x.ticker: x for x in plan.links}
    for link in plan.links:
        current = journal.observe(plan, link, **context)
        previous = latest.get((ref, link.identity))
        readings[link.ticker] = current, previous
        if not current:
            outcome = "No comparison"
            state = "Recheck sources" if previous else "Awaiting evidence"
        else:
            outcome = current.test.direction
            state = ("Reviewed" if previous.evidence == current.evidence else "Evidence changed") if previous else "Open"
        if state != "Reviewed":
            open_names.append(link.ticker)
        rows.append((link.ticker, link.role, link.test, link.start, link.end, outcome, state))
    fields = ("Holding", "Role", "Challenge", "Start", "End", "10-Q vs challenge", "Review")
    st.html(view._wrap(view._table("Portfolio thesis tests", fields, rows)))
    from src.holdings_filed_warnings import Signal, signal
    if isinstance(split, Signal):
        from src.holdings_expectations import expectations
        try:
            current_signal = signal(plan, readings, expectations(root)[0])
        except (OSError, ValueError, RecursionError):
            current_signal = None
        if current_signal != split:
            st.warning("These linked results changed. Reopen Daily research to check the current evidence.")
            return
        st.session_state[prefix+"-rules"] = True
        st.text(split.reason, width="stretch")
        split = None
    from src.holdings_sales_readthrough import SalesCue, render as compare_sales
    sales_focus = split if isinstance(split, SalesCue) else None
    compare_sales(st, root, plan, readings, context, prefix, focus=sales_focus, plans=plans)
    if sales_focus:
        split = None
    if len(plan.links) >= 2 and any(current for current, _ in readings.values()):
        from src.holdings_linked_moves import render_moves
        render_moves(st, root, profile, plan, readings, context, prefix)
    if isinstance(plan, journal.RangeInvestigation):
        from src.holdings_explanation_consistency import compare_investigations
        from src.holdings_explanation_ranges import show
        from src.holdings_joint_explanations import render as render_combination
        from src.holdings_open_contradictions import Conflict, render as render_conflict
        from src.holdings_paired_explanations import render
        from src.holdings_prediction_alignment import review
        from src.holdings_prediction_guidance import render_guidance
        from src.holdings_staggered_results import Awaiting
        show(st, plan, readings)
        conflict = split if isinstance(split, Conflict) else None
        render_conflict(st, root, profile, plan, plans, context["now"], conflict, prefix)
        if conflict:
            split = None
        compare_investigations(st, profile, plan, plans, latest, readings, context, prefix)
        render_combination(st, plan, plans, latest, profile, context, prefix)
        review(st, root, plan, readings, prefix, plans, context["now"])
        first = isinstance(split, Awaiting)
        render_guidance(st, root, plan, readings, context, prefix, focus=None if first else split)
        render(st, root, profile, plan, plans, readings, context, revision, prefix, focus=split if first else None)
        if first and (verified := readings[split.filed][0]) and verified.evidence == split.evidence:
            focus = links[split.filed].identity
    st.caption("Same direction means the challenge occurred. Opposite or flat results cannot prove the thesis. "
               "Missing comparisons are unscored. Check the original filings and definitions.")
    if any(current for current, _ in readings.values()) and st.checkbox(
            "Which forecast rules caught the filed results?", key=prefix+"-rules"):
        from src.holdings_rule_outcomes import render_outcomes
        target = render_outcomes(st, root, plan, readings, prefix, context)
        if target:
            focus = links[target].identity
    if not isinstance(plan, journal.Investigation):
        from src.holdings_event_challenge import challenge, revisit
        if isinstance(plan, journal.FollowUp):
            revisit(st, plan, plans.get(plan.source), context, readings, prefix)
        if split and split != journal.open_split(plan, readings, plans):
            st.warning("The mixed results changed. Reopen Daily research to check the current filing comparisons.")
            return
        proposal = challenge(st, plan, readings, context, prefix, split=split)
        if proposal:
            _draft(st, root, profile, revision, context["now"], prefix, proposal=proposal, context=context)
        _shock(st, plan, profile, context, prefix)
    if focus and focus in plan.identities:
        st.session_state[prefix+"-inspect"] = focus[0]
    selected = st.selectbox("Review one company test", list(links), key=prefix+"-inspect",
                            index=list(links).index(open_names[0]) if open_names else 0)
    link, (current, previous) = links[selected], readings[selected]
    if isinstance(plan, journal.Investigation):
        from src.holdings_decision_path import render as render_path
        render_path(st, plan, link, plans, latest, context, profile, prefix)
    if previous:
        st.text(f"My earlier review · {previous.saved_at[:10]} UTC\n{previous.reading}\n{previous.note}", width="stretch")
        if isinstance(previous, journal.Judgment):
            from src.holdings_investigation_review import show_judgment
            show_judgment(st, previous, plan, prefix)
    if not current:
        st.caption(f"{selected} · Check the period and refresh Monitor and Financials for both original filings. "
                   "The baseline must predate the saved test.")
        return
    st.text(current.reading, width="stretch")
    with st.container(horizontal=True):
        for end, url in current.test.sources:
            st.link_button(f"{selected} · Original 10-Q · {end}", url, key=prefix+selected+end)
    if previous and previous.evidence == current.evidence:
        if isinstance(previous, journal.Judgment):
            return previous, current
        return
    if isinstance(plan, journal.Investigation):
        from src.holdings_investigation_review import render_judgment
        render_judgment(st, root, profile, revision, plan, link, current, context, prefix)
        return
    token = _scope(prefix, link, current, revision, _monitor_revision(st))
    note = st.text_input(f"What should the next {selected} estimate take into account?", max_chars=240,
                         key=token+"-lesson").strip()
    decision = _scope(token, note)
    confirmed = st.checkbox(f"I reviewed the {selected} comparison and my interpretation",
                            disabled=not note, key=decision+"-confirm")
    if st.button(f"Save {selected} lesson", disabled=not (note and confirmed), key=decision+"-save") and note and confirmed:
        try:
            journal.save_lesson(root, profile.revision, revision, plan, link, current, note, context, _monitor_revision(st))
        except (OSError, ValueError, RecursionError):
            st.warning("Could not verify this lesson. Reopen the comparison to check the latest evidence.")
            return
        st.rerun()


def render_portfolio_tests(st, root, profile, **context):
    focus = st.session_state.pop("hp-portfolio-focus", None)
    new_test = st.session_state.pop("hp-new-linked-test", None)
    scope = _scope("portfolio-tests", profile.revision)
    if focus or new_test:
        st.session_state[scope] = True
    single = len(profile.positions) == 1
    if not st.checkbox("Review my business tests" if single else "Test one event across holdings", key=scope):
        return
    try:
        plans, latest, revision = journal.load_tests(root, profile, context["now"])
    except (OSError, ValueError, RecursionError):
        st.warning("Private portfolio tests could not be verified. Company results remain available.")
        return
    select = scope+"-choice"
    if new_test:
        if new_test[0] != profile.revision or single:
            st.warning("Holdings changed. Reopen the original judgment.")
            return
        st.session_state[select] = None
        st.session_state[scope+"-source"] = new_test[1]
    if focus:
        if focus[0] != profile.revision or focus[1] not in plans:
            st.warning("This group changed. Reopen Daily research.")
            return
        st.session_state[select] = focus[1]
    if plans:
        from src.holdings_judgment_history import render_history
        from src.holdings_warning_timeline import render as render_warnings
        render_warnings(st, root, plans, latest, context, profile, scope)
        render_history(st, plans, latest, context, scope, profile)
        choices = list(reversed(plans)) + ([] if single else [None])
        ref = st.selectbox("Portfolio test", choices, key=select,
                           format_func=lambda k: (f"{plans[k].event} · {plans[k].review_by} ET · "
                                                  f"{', '.join(x.ticker for x in plans[k].links)}"
                                                  if k else "Plan another test"))
        if ref:
            split = focus[3] if focus and len(focus) == 4 else None
            return _review(st, plans[ref], latest, root, profile, revision, context, focus[2] if focus else None,
                           plans, split)
    if single:
        st.caption("Start an investigation below to set a test for this holding.")
    else:
        _draft(st, root, profile, revision, context["now"], scope)


def recall_lesson(st, root, profile, key, cutoff, start, end, basis, *, forecasts=(), context=None):
    try:
        plans, latest, _ = journal.load_tests(root, profile, cutoff)
    except (OSError, ValueError, RecursionError):
        st.caption("Portfolio lessons could not be verified. You can still enter an independent estimate.")
        return
    entries = [(lesson, plans[ref]) for (ref, identity), lesson in latest.items()
               if identity == key and plans[ref].links[plans[ref].identities.index(key)].end < start.isoformat()]
    if not entries:
        return
    lesson, plan = max(entries, key=lambda pair: _utc_timestamp(pair[0].saved_at))
    token = _scope("portfolio-lesson", profile.revision, lesson, start, end, basis)
    if st.checkbox(f"Recall my last {key[0]} portfolio test", key=token):
        link = plan.links[plan.identities.index(key)]
        st.text(f"{plan.event} · {link.role}\n{link.test}\n{lesson.reading}\n"
                f"My lesson · {lesson.saved_at[:10]} UTC · {lesson.note}", width="stretch")
        st.caption("Historical judgment only. Recheck for corrections in Business review before using it. "
                   "Nothing is copied into your estimate.")
        if context and forecasts:
            from src.holdings_rule_outcomes import recall_outcome
            recall_outcome(st, plan, link, lesson, forecasts, basis, context, token)
