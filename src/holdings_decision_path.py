"""Inspect successive owner decisions without stitching together unrelated company tests."""
from dataclasses import dataclass

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_judgment_history import _matches, _replay


@dataclass(frozen=True)
class Step:
    plan: journal.Investigation
    link: journal.Link
    review: journal.Judgment | None
    origin: str

    @property
    def title(self):
        return f"{self.link.ticker} · {self.link.end} · {self.plan.saved_at[:19]} UTC"


def chronology(plans, latest, ref, key):
    """Only a reference to the exact latest owner decision can establish a previous step."""
    index = {journal.reference(d): d for (owner, identity), d in latest.items()
             if identity == key and isinstance(d, journal.Judgment) and d.identity == key and d.plan == owner}
    steps, seen = [], set()
    while ref not in seen:
        seen.add(ref)
        plan = plans.get(ref)
        if (not isinstance(plan, journal.Investigation) or journal.reference(plan) != ref
                or key not in plan.identities):
            break
        link = plan.links[plan.identities.index(key)]
        parent = index.get(plan.source) if len(plan.links) == 1 else None
        prior = plans.get(parent.plan) if parent else None
        origin = "First linked test"
        if (not isinstance(prior, journal.Investigation) or key not in prior.identities
                or parent.plan != journal.reference(prior)
                or prior.links[prior.identities.index(key)].end >= link.start):
            parent = None
        elif parent.follow_up:
            if parent.next_plan(prior) == plan:
                origin = "Set at judgment"
            else:
                parent = None
        elif (parent.position == journal.JUDGMENTS[0] and _utc_timestamp(parent.saved_at) < _utc_timestamp(plan.saved_at)
              and not isinstance(plan, journal.RangeRetest)):
            origin = "Opened later"
        else:
            parent = None
        review = latest.get((ref, key))
        if review and (not isinstance(review, journal.Judgment) or review.identity != key or review.plan != ref):
            return ()
        steps.append(Step(plan, link, review, origin))
        if not parent:
            return tuple(reversed(steps))
        ref = parent.plan
    return ()


@dataclass(frozen=True)
class Evidence:
    result: journal.Observation | None
    issue: str
    original: journal.Observation | None
    contrast: str


def inspect(steps, context):
    """Do not count a result after a broken link as a verified repeat of an earlier challenge."""
    results, intact = [], True
    for i, step in enumerate(steps):
        link, plan, review = step.link, step.plan, step.review
        found = journal.observe(plan, link, **context)
        issue = ""
        if review and not _matches(found, review, link, context):
            issue = "Recheck reviewed evidence"
        elif not found:
            issue = "Awaiting quarter" if link.end >= context["now"].date().isoformat() else "Check filing evidence"
        intact = intact and not issue
        original, verdict = None, "—"
        if i and intact:
            # Replaying a direction cannot borrow the later plan's independent range predictions.
            plain = journal.Investigation(plan.event, plan.question, (link,), plan.review_by, plan.source,
                                          plan.saved_at, plan.opening)
            replay = _replay(steps[0].link, plain, results[0].result, found, context)
            original, verdict = replay.observation, replay.outcome
        elif i and not issue:
            verdict = "Earlier evidence unavailable"
        results.append(Evidence(found, issue, original, verdict))
    return results


def render(st, plan, link, plans, latest, context, profile, prefix):
    if not isinstance(plan, journal.Investigation) or len(plan.links) != 1:
        return
    steps = chronology(plans, latest, journal.reference(plan), link.identity)
    if len(steps) < 2 or not st.checkbox("How did my judgment and test change over time?",
                                        key=_scope(prefix, steps, "decisions")):
        return
    results = inspect(steps, context)
    rows, exceptions = [], []
    first = steps[0]
    for i, (step, result) in enumerate(zip(steps, results, strict=True)):
        earlier = steps[i-1]
        changed = []
        if i:
            if earlier.plan.event != step.plan.event:
                changed.append("Explanation")
            if earlier.plan.question != step.plan.question:
                changed.append("Alternative")
            if earlier.link.test != step.link.test:
                changed.append("Test")
        status = result.issue or ("Challenged" if result.result.test.direction == "Same direction"
                                  else "Flat" if result.result.test.direction == "No change" else "Opposite")
        if result.contrast in ("Original only", "Replacement only"):
            exceptions.append(i)
        rows.append((step.link.end, step.origin, ", ".join(changed) or ("Same terms" if i else "—"),
                     step.link.test, status, step.review.position if step.review else "Open", result.contrast))
    fields = ("End", "Origin", "Changed since prior", "Test saved then", "Result", "My decision", "Which triggered?")
    st.html(view._wrap(view._table(f"{link.ticker} · Decision history for this explanation", fields, rows)))
    st.caption(f"Original condition · {first.link.test} The last column applies it to each later quarter alongside "
               "the test you actually chose. Each needs a filing baseline available at the later save. A replay "
               "cannot count as a forecast. A later investigation may have been opened well after a judgment.")
    if exceptions:
        dates = ", ".join(steps[i].link.end for i in exceptions)
        st.text(f"The original and later tests disagreed for {dates}. What new evidence justified changing the test?")
    scope = _scope(prefix, steps, results)
    chosen = st.selectbox("Review a step in this decision history", list(range(len(steps))),
                          index=exceptions[-1] if exceptions else len(steps)-1,
                          format_func=lambda i: steps[i].title, key=scope)
    if chosen not in range(len(steps)):
        return
    step, item = steps[chosen], results[chosen]
    st.text(f"Saved {step.plan.saved_at} · {step.plan.event}\nAlternative · {step.plan.question}\n"
            f"{step.link.start} to {step.link.end} · {step.link.test}", width="stretch")
    if step.review:
        decision = step.review
        st.text(f"Reviewed {decision.saved_at} · {decision.position}\nReason · {decision.reason}\n"
                f"Lesson · {decision.note}" + (f"\nRevision · {decision.revised}" if decision.revised else ""),
                width="stretch")
    if item.issue:
        st.caption(item.issue)
    else:
        st.text(item.result.reading, width="stretch")
        sources = dict(item.result.test.sources)
        if item.original and step.link.test != first.link.test:
            st.text(f"Original condition on this filing · {item.original.test.result}", width="stretch")
            sources.update(item.original.test.sources)
        with st.container(horizontal=True):
            for end, url in sorted(sources.items()):
                st.link_button(f"Decision history · 10-Q · {end}", url, key=_scope(scope, chosen, end))
    if step.plan != plan:
        st.button("Open this earlier investigation", key=scope+"-open", on_click=st.session_state.__setitem__,
                  args=("hp-portfolio-focus", (profile.revision, journal.reference(step.plan), link.identity)))
