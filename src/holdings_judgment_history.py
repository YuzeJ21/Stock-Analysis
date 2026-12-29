"""Revisit an owner's decision using only the follow-up fixed at that decision."""
from dataclasses import dataclass, replace

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_measure_guidance import similar_quarter_length


@dataclass(frozen=True)
class Replay:
    outcome: str
    observation: journal.Observation | None = None


@dataclass(frozen=True)
class Trace:
    plan: journal.Investigation
    decision: journal.Judgment
    follow: journal.Investigation
    before: journal.Observation | None
    after: journal.Observation | None
    issue: str
    replay: Replay | None = None

    @property
    def status(self):
        if self.issue:
            return self.issue
        earlier = self.before.test.direction == "Same direction"
        later = self.after.test.direction == "Same direction"
        if earlier:
            return "Challenged again" if later else "Challenge did not recur"
        return "New challenge" if later else "Neither triggered"

    @property
    def link(self):
        return self.plan.links[self.plan.identities.index(self.decision.identity)]


def _matches(observation, decision, link, context):
    if not observation or (observation.evidence, observation.reading) != (decision.evidence, decision.reading):
        return False
    filing = original_period_filing(context["inventories"][link.identity], link.end)
    return filing and _utc_timestamp(filing["accepted_at"]) <= _utc_timestamp(decision.saved_at)


def _replay(link, follow, before, after, context):
    """Change only the condition. The original baseline must be knowable at the follow-up lock."""
    later = follow.links[0]
    if link.end >= later.start or not similar_quarter_length(link, _iso_date(later.start), _iso_date(later.end)):
        return Replay("Unknown · quarter lengths differ or overlap")
    replay_link = replace(later, test=link.test)
    hypothetical = replace(follow, links=(replay_link,))
    result = journal.observe(hypothetical, replay_link, **context)
    if not result or result.test.sources[-1] != after.test.sources[-1]:
        return Replay("Unknown · original comparison unavailable")
    if result.test.revenue_basis != before.test.revenue_basis:
        return Replay("Unknown · definition changed")
    old = result.test.direction == "Same direction"
    new = after.test.direction == "Same direction"
    if old:
        return Replay("Both" if new else "Original only", result)
    return Replay("Replacement only" if new else "Neither", result)


def trace(plans, latest, decision, context):
    """An unrelated test of the same issuer or an obsolete decision cannot fill a missing link."""
    if not isinstance(decision, journal.Judgment) or not decision.follow_up:
        return
    plan = plans.get(decision.plan)
    key = decision.identity
    if not plan or latest.get((decision.plan, key)) != decision:
        return
    follow = decision.next_plan(plan)
    ref = journal.reference(follow)
    if plans.get(ref) != follow:
        return
    link = plan.links[plan.identities.index(key)]
    later = follow.links[0]
    before = journal.observe(plan, link, **context)
    after = journal.observe(follow, later, **context)
    reviewed = latest.get((ref, key))
    issue = ""
    replay = None
    if not _matches(before, decision, link, context):
        issue = "Recheck original evidence"
    elif reviewed and not _matches(after, reviewed, later, context):
        issue = "Recheck later evidence"
    elif not after:
        issue = "Awaiting later filing" if _iso_date(later.end) >= context["now"].date() else "Later result unknown"
    elif link.test != later.test:
        issue = "Different challenge"
        replay = _replay(link, follow, before, after, context)
    elif link.end >= later.start or not similar_quarter_length(link, _iso_date(later.start), _iso_date(later.end)):
        issue = "Different quarter lengths or overlap"
    elif before.test.revenue_basis != after.test.revenue_basis:
        issue = "Definition changed"
    return Trace(plan, decision, follow, before, after, issue, replay)


def _show_replay(st, row, scope):
    replay = row.replay
    st.text(f"Which conditions triggered on the later filing? {replay.outcome}", width="stretch")
    if not replay.observation:
        st.caption("The replacement test stands on its own. The original condition could not be compared.")
        return
    st.text(f"Original condition replayed · {row.link.test}\n{replay.observation.reading}", width="stretch")
    with st.container(horizontal=True):
        for end, url in replay.observation.test.sources:
            st.link_button(f"Replay · 10-Q · {end}", url, key=_scope(scope, "replay", end))
    if replay.outcome == "Original only":
        st.text("Why did you replace this condition? Does the new result change that reasoning?")
    elif replay.outcome == "Replacement only":
        st.text("What did the replacement reveal that your original test would have missed?")
    else:
        st.caption("The two tests agreed on this filing. They may use different measures or comparison periods.")
    st.caption("Only the replacement was chosen for the later quarter. This replay leaves your judgment unchanged.")


def detail(st, row, scope):
    decision = row.decision
    st.text(f"{decision.ticker} · {decision.position} · {decision.saved_at[:10]} UTC\n"
            f"Original view · {row.plan.event}\nAlternative · {row.plan.question}\n"
            f"Reason · {decision.reason}\nView tested next · {row.follow.event}\nNext check · {decision.note}",
            width="stretch")
    if row.issue == "Recheck original evidence":
        st.warning("The original review can no longer be matched. Current filing readings are shown separately.")
        st.text(f"Reading saved at review · {decision.reading}", width="stretch")
    for label, link, result in (("Earlier", row.link, row.before), ("Later", row.follow.links[0], row.after)):
        st.text(f"{label} challenge · {link.test} · {link.start} to {link.end}\n"
                + (result.reading if result else "No verified comparison."), width="stretch")
        if result:
            with st.container(horizontal=True):
                for end, url in result.test.sources:
                    st.link_button(f"{label} test · 10-Q · {end}", url, key=_scope(scope, label, end))
    if row.issue:
        st.caption(f"{row.issue}. Excluded from repeat counts. Check the individual tests before drawing a conclusion.")
        if row.replay:
            _show_replay(st, row, scope)
    elif row.status == "Challenged again":
        st.text("The named challenge occurred twice. What evidence could distinguish the two explanations now?")
    else:
        st.caption(f"{row.status}. A flat or opposite result cannot establish why the business changed.")


def render_history(st, plans, latest, context, scope, profile):
    from src.holdings_judgment_ranges import review_judgments
    review_judgments(st, plans, latest, context, scope, profile)
    decisions = [d for d in latest.values() if isinstance(d, journal.Judgment)]
    if not any(d.follow_up for d in decisions) or not st.checkbox(
            "What happened after I kept or revised a view?", key=scope+"-follow"):
        return
    rows = [r for d in decisions if (r := trace(plans, latest, d, context))]
    if not rows:
        st.caption("No linked follow-up could be verified.")
        return
    rows.sort(key=lambda r: (r.status == "Challenged again", _utc_timestamp(r.decision.saved_at)), reverse=True)
    summary = []
    for position in journal.JUDGMENTS:
        group = [r for r in rows if r.decision.position == position]
        if not group:
            continue
        comparable = [r for r in group if not r.issue]
        previously = [r for r in comparable if r.before.test.direction == "Same direction"]
        repeated = [r for r in previously if r.status == "Challenged again"]
        periods = {(r.decision.identity, r.follow.links[0].end) for r in repeated}
        summary.append((position, len(comparable), len(previously), len(repeated), len(periods),
                        len(group) - len(comparable)))
    fields = ("My judgment", "Comparable pairs", "First challenged", "Challenged again",
              "Distinct later company quarters with repeats", "Excluded")
    st.html(view._wrap(view._table("What followed my judgments", fields, summary)))
    st.caption(f"{len(decisions)-len(rows)} other current judgments have no linked follow-up here. "
               "Each row counts decisions. Several can use one filing. Only matching challenges, definitions and "
               "similar quarter lengths count. Owners choose which views to retest. This cannot measure bias or skill.")
    details = [(r.decision.ticker, r.link.end, r.decision.position, r.follow.links[0].end, r.status) for r in rows]
    st.html(view._wrap(view._table("Filing results after my decisions",
                                  ("Holding", "First quarter", "Decision", "Next test period", "Outcome"), details)))
    switched = [r for r in rows if r.link.test != r.follow.links[0].test]
    if switched:
        st.markdown("**What would the original test have caught?**")
        checks = [(r.decision.ticker, r.decision.position, r.follow.links[0].end, r.link.test,
                   r.follow.links[0].test, r.replay.outcome if r.replay else f"Unknown · {r.issue}")
                  for r in switched]
        fields = ("Holding", "My judgment", "Later quarter", "Original", "Replacement", "Which triggered?")
        st.html(view._wrap(view._table("Changed tests on the later filing", fields, checks)))
        st.caption("The replay uses the same later 10-Q and the baseline for each condition available at the "
                   "follow-up decision. Changing a test can be justified. Select a judgment to inspect why it changed.")
    token = _scope(scope, tuple((r.decision, r.status, r.replay) for r in rows))

    def label(i):
        r = rows[i]
        replay = f" · {r.replay.outcome}" if r.replay else ""
        return f"{r.decision.ticker} · {r.decision.saved_at} · {r.status}{replay}"

    row = rows[st.selectbox("Trace one judgment", range(len(rows)), format_func=label, key=token)]
    detail(st, row, _scope(token, row.decision))
    target = row.plan if row.issue == "Recheck original evidence" else row.follow
    action = "Reopen original test" if target is row.plan else "Open the follow-up test"
    if st.button(action, key=_scope(token, row.decision, target, row.before, row.after)):
        st.session_state["hp-portfolio-focus"] = profile.revision, journal.reference(target), row.decision.identity
        st.rerun()
