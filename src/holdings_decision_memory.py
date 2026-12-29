"""Bring earlier reviewed tests to a new explanation without copying the earlier judgment."""
from dataclasses import dataclass

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_measure_guidance import similar_quarter_length
from src.holdings_thesis_filings import filing_prediction


@dataclass(frozen=True)
class Recall:
    plan: journal.Plan
    link: journal.Link
    lesson: journal.Lesson
    current: journal.Observation | None
    differences: tuple

    @property
    def verified(self):
        return bool(self.current and self.current.evidence == self.lesson.evidence)

    @property
    def eligible(self):
        return self.verified and not self.differences


def recall(plans, history, proposed, context):
    """Retrieve by exact company identity and test subject, never by similar prose alone."""
    subject, direction, window = filing_prediction(proposed.test)
    result = []
    for (ref, key), lesson in history.items():
        if key != proposed.identity or ref not in plans or _utc_timestamp(lesson.saved_at) > context["now"]:
            continue
        plan = plans[ref]
        link = plan.links[plan.identities.index(key)]
        old_subject, old_direction, old_window = filing_prediction(link.test)
        if old_subject != subject or link.end >= proposed.start:
            continue
        differences = []
        if old_window != window:
            differences.append("The comparison window changed between quarterly and year-over-year.")
        if old_direction != direction:
            differences.append("The direction that would challenge your explanation has reversed.")
        if not similar_quarter_length(link, _iso_date(proposed.start), _iso_date(proposed.end)):
            differences.append("Quarter lengths differ by more than 14 days.")
        current = journal.observe(plan, link, **context)
        result.append(Recall(plan, link, lesson, current, tuple(differences)))
    return sorted(result, key=lambda r: (r.eligible, r.verified, _utc_timestamp(r.lesson.saved_at)), reverse=True)


def _show(st, case, scope):
    old, lesson = case.link, case.lesson
    st.text(f"Earlier view · {case.plan.saved_at}\n{case.plan.event}\n{case.plan.question}\n"
            f"Earlier test · {old.start} to {old.end} · {old.test}", width="stretch")
    st.text(f"My review · {lesson.saved_at}\n{lesson.note}", width="stretch")
    if isinstance(lesson, journal.Judgment):
        st.text(f"{lesson.position} · {lesson.reason}" + (f"\n{lesson.revised}" if lesson.revised else ""),
                width="stretch")
    if not case.verified:
        st.warning("The original result changed or cannot be verified now. Treat this as historical memory only.")
        return
    st.text(case.current.reading, width="stretch")
    for end, url in case.current.test.sources:
        st.link_button(f"{old.ticker} · Earlier 10-Q · {end}", url, key=_scope(scope, end))
    if case.differences:
        st.caption(" ".join(case.differences) + " Check the original terms before relying on this analogy.")
    else:
        st.caption("Same issuer, measure, direction and comparison window. The reporting definition in the "
                   "future filing is still unknown. What could make the earlier lesson misleading this time?")


def _local_question(st, cases, explanation, alternative, scope, inventory):
    # A single reported outcome can support more than one historical owner note.
    unique = {}
    for case in cases:
        if case.eligible:
            test = case.current.test
            unique.setdefault((test.sources, test.result), case)
    if not unique:
        return
    choices = list(unique.values())
    with st.expander("Ask this Mac which prior result to question"):
        st.caption("Choose up to four checked observations. Only the two proposed explanations and the selected "
                   "result wording with filing acceptance dates go to Apple’s on-device model. No private review "
                   "notes or valuation records are included. The model may abstain. No cloud fallback.")

        def label(i):
            test = choices[i].current.test
            return f"{test.intervals} · {test.result}"

        picked = st.multiselect("Earlier observations to compare", list(range(len(choices))), format_func=label,
                                max_selections=4, key=scope+"-picked")
        if not picked or any(i not in range(len(choices)) for i in picked):
            return
        selected = dict(zip("ABCD", [choices[i] for i in picked]))
        ticket = _scope(scope, explanation, alternative, picked)
        state = "hp-decision-memory-question"
        if st.button("Choose a result and question on this Mac", key=ticket+"-ask"):
            excerpts = {}
            for code, case in selected.items():
                test = case.current.test
                anchor = original_period_filing(inventory, case.link.end)
                accepted = _utc_timestamp(anchor["accepted_at"]) if anchor else None
                if not accepted:
                    st.caption("Could not verify the filing date for this selection.")
                    return
                excerpts[code] = accepted.date(), f"{test.intervals} · {test.result}", ""
            st.session_state[state] = ticket, local.select_passage(explanation, alternative, excerpts)
            st.rerun()
        previous, result = st.session_state.get(state, (None, None))
        if previous != ticket:
            return
        if not isinstance(result, tuple):
            st.caption(local._HOLDS.get(result, local._HOLDS["unavailable"]))
            return
        code, angle = result
        if code in selected and angle in local._TESTS:
            test = selected[code].current.test
            st.text(f"Suggested comparison · {test.intervals} · {test.result}", width="stretch")
            st.text("\n".join(local._TESTS[angle]), width="stretch")
            for end, url in test.sources:
                st.link_button(f"Suggested result · 10-Q · {end}", url, key=_scope(ticket, end))


def render_recall(st, plans, history, links, context, explanation, alternative, scope, *, predictions=()):
    by_name = {link.ticker: link for link in links if any(key == link.identity for _, key in history)}
    if not by_name or not st.checkbox("Compare with an earlier judgment", key=_scope(scope, links)):
        return
    name = st.selectbox("Whose filing history?", list(by_name), key=scope+"-name")
    link = by_name[name]
    cases = recall(plans, history, link, context)
    if not cases:
        st.caption("No earlier reviewed test of this measure for the same company before your proposed quarter.")
        return
    token = _scope(scope, link, tuple((case.lesson, case.verified, case.differences) for case in cases))
    st.caption("Checked tests with the same direction, window and comparable duration appear first, newest first. "
               "The earlier judgment stays separate from your new explanation.")

    def describe(i):
        row = cases[i]
        status = "Comparable test" if row.eligible else "Different test" if row.verified else "Historical only"
        return f"{row.link.end} · {row.link.test} · {status} · Reviewed {row.lesson.saved_at[:10]}"

    index = st.selectbox("My earlier decisions", list(range(len(cases))), format_func=describe, key=token+"-case")
    _show(st, cases[index], token)
    from src.holdings_judgment_ranges import replay_draft
    replay_draft(st, cases[index], context, predictions[links.index(link)] if predictions else None)
    from src.holdings_judgment_history import detail, trace
    lesson = cases[index].lesson
    if (isinstance(lesson, journal.Judgment) and lesson.follow_up
            and st.checkbox("Check the follow-up before reusing this judgment", key=_scope(token, index, lesson))):
        if row := trace(plans, history, lesson, context):
            detail(st, row, _scope(token, index, "follow"))
        else:
            st.caption("Could not verify the follow-up for this judgment.")
    question = st.selectbox("What could differ this time?", list(local._TESTS), key=token+"-angle",
                            format_func=lambda k: local._TESTS[k][0])
    st.text(local._TESTS[question][1], width="stretch")
    _local_question(st, cases, explanation, alternative, token, context["inventories"].get(link.identity))
