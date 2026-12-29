"""Ask whether one explanation fits both companies' precommitted ranges."""
from dataclasses import replace
from datetime import timedelta

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_explanation_ranges import _label, enter_ranges
from src.holdings_hypothesis_ui import _monitor_revision


def joint(verdicts):
    if len(verdicts) != 2 or any(v.startswith("Unknown") for v in verdicts):
        return None
    if "Neither" in verdicts:
        return "At least one result falls outside both predictions."
    if set(verdicts) == {"Original only", "Alternative only"}:
        return "The companies point to different explanations. Neither fits both."
    if "Original only" in verdicts:
        return "Only the original ranges fit both results."
    if "Alternative only" in verdicts:
        return "Only the alternative ranges fit both results."
    if verdicts == ("Both", "Both"):
        return "Both explanations fit both results."


def _fit(plan, results):
    return joint(tuple(pair.assess(link, result.test if result else None)[1]
                       for link, pair, result in zip(plan.links, plan.predictions, results, strict=True)))


def _previous(st, plan, plans, context, scope):
    parent = plans.get(plan.source)
    if not parent:
        return
    results = tuple(journal.observe(parent, link, **context) for link in parent.links)
    if not all(results) or tuple(r.evidence for r in results) != plan.evidence:
        st.warning("Earlier evidence changed or is unavailable. Check the original test before comparing rounds.")
    else:
        st.text(f"Previous quarter tested · {parent.links[0].end} · {_fit(parent, results)}")
    if st.button("Open previous paired test", key=scope+"-previous"):
        return plan.source


def _challenge(st, plan, results, context, scope):
    choices = {}
    for code, link, pair, result in zip("AB", plan.links, plan.predictions, results, strict=True):
        anchor = original_period_filing(context["inventories"][link.identity], link.end)
        accepted = _utc_timestamp(anchor["accepted_at"]) if anchor else None
        if not accepted:
            return
        actual, verdict = pair.assess(link, result.test)
        a, b, c, d = pair.values
        text = (f"{link.start} to {link.end} · {_label(link, pair.basis)} · Original {a:f} to {b:f} · "
                f"Alternative {c:f} to {d:f} · Filed {actual} · Range fit · {verdict}")
        choices[code] = accepted.date(), text, ""
        st.text(f"{code} · {link.ticker} · Accepted {accepted.date()} UTC\n{text}", width="stretch")
        for end, url in result.test.sources:
            st.link_button(f"{code} · {link.ticker} · 10-Q · {end}", url, key=_scope(scope, code, end))
    st.caption("Which assumption would you change if only one of the two results repeated? "
               "The optional Mac question uses your two saved explanations and these dated range comparisons. "
               "No notes, links or company labels are added. No cloud fallback.")
    state = "hp-paired-question"
    ticket = _scope(scope, choices)
    if st.button("Ask this Mac which prediction to question", key=ticket+"-ask"):
        st.session_state[state] = ticket, local.select_passage(plan.event, plan.question, choices)
    prior, answer = st.session_state.get(state, (None, None))
    if prior != ticket:
        return
    if isinstance(answer, tuple) and answer[0] in choices and answer[1] in local._TESTS:
        st.text(f"Question for {answer[0]} · " + "\n".join(local._TESTS[answer[1]]), width="stretch")
    else:
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))


def render(st, root, profile, plan, plans, readings, context, revision, prefix, *, focus=None):
    from src.holdings_portfolio_test_ui import _interval
    from src import holdings_staggered_results as staggered

    if len(plan.links) != 2:
        return
    if isinstance(plan, journal.RangeRetest):
        if ref := _previous(st, plan, plans, context, prefix):
            st.session_state["hp-portfolio-focus"] = profile.revision, ref, None
            st.rerun()
    results = tuple(readings[link.ticker][0] for link in plan.links)
    cue = staggered.awaiting(plan, results, context)
    if focus and focus != cue:
        st.warning("The paired filing evidence changed. Check the current comparisons before trying another case.")
        return
    verdict = _fit(plan, results)
    if cue or verdict:
        from src.holdings_margin_readthrough import render as compare_margins
        compare_margins(st, root, plan, results, context, prefix)
    if not verdict:
        st.caption("Paired conclusion open. Both companies need a verified reading on their original definition.")
        if cue:
            staggered.render(st, root, plan, results, context, prefix, cue, focus=focus)
        return
    st.text(f"Across both companies · {verdict}")
    st.caption("Each result is checked against its own predicted level. Directions and individual reviews stay separate.")
    scope = _scope(prefix, tuple(r.evidence for r in results), revision, _monitor_revision(st))
    if not st.checkbox("Challenge these predictions together", key=scope+"-challenge"):
        return
    _challenge(st, plan, results, context, scope)
    for ref, child in plans.items():
        if isinstance(child, journal.RangeRetest) and child.source == journal.reference(plan):
            if child.evidence == tuple(r.evidence for r in results):
                if st.button(f"Open paired retest · {child.links[0].end}", key=scope+"-open"):
                    st.session_state["hp-portfolio-focus"] = profile.revision, ref, None
                    st.rerun()
                return
            st.caption("An earlier retest used different evidence. It remains in the portfolio test history.")
    if not st.checkbox("Retest both explanations in a future quarter", key=scope+"-repeat"):
        return
    st.caption("Keep the two explanations, companies and measures. Set fresh ranges for the same future quarter. "
               "Saving this test leaves each company judgment open for your own review.")
    start, end = _interval(st, "Retest", context["now"], scope)
    if not start or not end or start.isoformat() <= plan.links[0].end:
        return
    links = tuple(replace(link, start=start.isoformat(), end=end.isoformat()) for link in plan.links)
    predictions = enter_ranges(st, [p.basis for p in plan.predictions], links, scope)
    if not predictions:
        return
    due = st.date_input("Review paired retest on (ET)", min_value=end+timedelta(days=1), value=None,
                        key=_scope(scope, end))
    if not due:
        return
    token = _scope(scope, links, predictions, due)
    checked = st.checkbox("I checked both filings and the new ranges", key=token+"-ok")
    if st.button("Save paired retest", disabled=not checked, key=token+"-save") and checked:
        try:
            child = journal.save_retest(root, profile, revision, plan, results, links, predictions, due.isoformat(),
                                        context, _monitor_revision(st))
        except (OSError, ValueError, RecursionError):
            st.warning("Could not confirm both filings or save this test. Reopen the comparison and check the dates.")
            return
        st.session_state["hp-portfolio-focus"] = profile.revision, journal.reference(child), None
        st.rerun()
