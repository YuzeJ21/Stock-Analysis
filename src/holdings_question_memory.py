"""Check an owner's kept explanations against a later question without inventing a follow-up."""
from dataclasses import dataclass

from src import holdings_passage_review as local, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_business_question import Answer
from src.holdings_judgment_history import _matches
from src.holdings_measure_guidance import similar_quarter_length
from src.holdings_thesis_filings import filing_prediction


@dataclass(frozen=True)
class Revisit:
    plan: journal.Investigation
    decision: journal.Judgment
    link: journal.Link
    original: journal.Observation
    answer: Answer
    index: int

    @property
    def latest(self):
        return self.answer.facts[self.index]

    @property
    def challenged(self):
        f = self.latest
        return f.before != f.after and (f.after > f.before) == self.original.test.expected_up

    @property
    def outcome(self):
        if self.original.test.direction == "Same direction":
            return "Challenged again" if self.challenged else "Did not recur"
        return "New challenge" if self.challenged else "Neither triggered"


def compare(plans, history, parsed, results, context, *, observations=None):
    """Match the original test irrespective of the direction used to ask today's question."""
    parts, window = parsed
    subjects = [s for s, _ in parts]
    cases, gaps = [], []
    if observations is None:
        observations = {}
    for (ref, key), decision in history.items():
        plan = plans.get(ref)
        if (not isinstance(plan, journal.Investigation) or not isinstance(decision, journal.Judgment)
                or decision.position != journal.JUDGMENTS[0] or decision.follow_up
                or decision.identity != key or key not in results or journal.reference(plan) != ref
                or decision.plan != ref or key not in plan.identities):
            continue
        link = plan.links[plan.identities.index(key)]
        subject, _, timing = filing_prediction(link.test)
        stamp = _utc_timestamp(decision.saved_at)
        if subject not in subjects or timing != window or stamp > context["now"]:
            continue
        answer = results[key]
        label = f"{link.ticker} · {link.end} · {link.test}"
        if answer.key != key or answer.issue or len(answer.reports) != 2 or key in context["incomplete"]:
            gaps.append((label, "No current checked comparison"))
            continue
        prior, current = answer.reports
        if (link.end >= current.period.start or stamp.date().isoformat() >= current.period.end
                or stamp >= current.accepted_at):
            gaps.append((label, "No later quarter ending after your decision"))
            continue
        if not similar_quarter_length(link, _iso_date(current.period.start), _iso_date(current.period.end)):
            gaps.append((label, "Different quarter lengths"))
            continue
        if (ref, key) not in observations:
            observations[ref, key] = journal.observe(plan, link, **context)
        original = observations[ref, key]
        if not _matches(original, decision, link, context):
            gaps.append((label, "Recheck the original evidence"))
            continue
        item = Revisit(plan, decision, link, original, answer, subjects.index(subject))
        if (item.latest.subject != original.test.subject or item.latest.basis != original.test.revenue_basis
                or prior.accepted_at > stamp):
            gaps.append((label, "Changed definition or later baseline unavailable when you decided"))
            continue
        cases.append(item)
    cases.sort(key=lambda c: (c.challenged, _utc_timestamp(c.decision.saved_at)), reverse=True)
    return cases, gaps


def _challenge(st, item, context, scope):
    plan, test = item.plan, item.original.test
    anchor = original_period_filing(context["inventories"][item.link.identity], item.link.end)
    prior, current = item.answer.reports
    terms = f"{prior.period.start} to {prior.period.end} → {current.period.start} to {current.period.end}"
    selected = {"A": (_utc_timestamp(anchor["accepted_at"]).date(), f"{test.intervals} · {test.result}", ""),
                "B": (current.accepted_at.date(), f"{terms} · {item.latest.statement}", "")}
    st.caption("Ask Apple’s on-device model to choose one of these two observations and a question. "
               "Only the original explanations below and the two dated observations are included. "
               "Your review notes and portfolio weights stay outside the request. No cloud fallback.")
    st.text(f"Original · {plan.event}\nAlternative · {plan.question}", width="stretch")
    for code, (day, text, _) in selected.items():
        st.text(f"{code} · SEC acceptance {day} UTC · {text}", width="stretch")
    ticket = _scope(scope, item, selected)
    state = "hp-question-kept-challenge"
    if st.button("Challenge my earlier explanation on this Mac", key=ticket+"-challenge"):
        st.session_state[state] = ticket, local.select_passage(plan.event, plan.question, selected)
        st.rerun()
    saved, answer = st.session_state.get(state, (None, None))
    if saved != ticket:
        return
    if isinstance(answer, tuple) and answer[0] in selected and answer[1] in local._TESTS:
        question, action = local._TESTS[answer[1]]
        st.text(f"Suggested question about {answer[0]} · {question}\n{action}", width="stretch")
    else:
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))


def challenged(cases, changes):
    """Only a retained holding with changed evidence can bring a kept decision back to Daily."""
    changed = {key for key, before, after, _ in changes if before and after and before.evidence != after.evidence}
    return tuple((item.link.ticker, journal.reference(item.decision), item.outcome)
                 for item in cases if item.challenged and item.link.identity in changed)


def render_memory(st, root, profile, parsed, companies, results, context, token, *, focus=()):
    try:
        plans, history, revision = journal.load_tests(root, profile, context["now"])
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify earlier judgments. The filed answers remain available.")
        return
    cases, gaps = compare(plans, history, parsed, results, context)
    if focus:
        first = focus[0][1]
        index = next((i for i, c in enumerate(cases) if c.challenged and journal.reference(c.decision) == first), None)
        if index is None:
            st.warning("This judgment changed. Reopen Daily research to check the current evidence.")
            return
    else:
        index = None
    st.caption("These are explanations you kept without scheduling a follow-up. Compare the same measure, "
               "definition and window with your original challenge direction. The later baseline had to be "
               "filed by your review. This comparison is retrospective. It cannot score a forecast or show "
               "that you still hold the view.")
    for label, reason in gaps:
        st.caption(f"{label} · {reason}")
    if not cases:
        st.caption("No verified earlier decision meets these conditions.")
        return
    fields = ("Holding", "Kept UTC", "Original challenge", "Then", "Latest", "What changed")
    rows = [(c.link.ticker, c.decision.saved_at[:10], c.link.test, c.link.end,
             c.answer.reports[-1].period.end, c.outcome) for c in cases]
    st.html(view._wrap(view._table("What I kept before this filing", fields, rows)))
    scope = _scope(token, revision, cases)
    if focus:
        st.session_state[scope] = index
    index = st.selectbox("Inspect an earlier judgment", list(range(len(cases))), index=None,
                         format_func=lambda i: f"{i+1} · " + " · ".join(rows[i][:3]), key=scope)
    if index is None or index not in range(len(cases)):
        return
    item = cases[index]
    d = item.decision
    st.text(f"Saved {item.plan.saved_at} · {item.link.test}\nKept {d.saved_at} · {d.reason}\n"
            f"My lesson · {d.note}", width="stretch")
    if item.challenged:
        st.text("What evidence would distinguish the explanation you kept from the alternative now?")
    else:
        st.text("The latest comparison did not trigger the original challenge. Other explanations may still fit.")
    sources = dict(item.original.test.sources)
    sources.update((q.period.end, q.period.source_url) for q in item.answer.reports)
    with st.container(horizontal=True):
        for end, url in sorted(sources.items()):
            st.link_button(f"{item.link.ticker} · Judgment 10-Q · {end}", url, key=_scope(scope, index, end))
    _challenge(st, item, context, scope)
    from src.holdings_question_retest import render_retest
    render_retest(st, item, companies[item.link.identity], parsed, context, root, profile, revision, plans,
                  _scope(scope, index))
