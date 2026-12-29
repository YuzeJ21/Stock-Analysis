"""Replay one proposed review rule over earlier, owner-reviewed business challenges."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_expectations import Expectation, _comparable_estimates
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_measure_guidance import similar_quarter_length
from src.holdings_rule_outcomes import evaluate
from src.holdings_thesis_filings import _SALES
from src.personal_refresh_store import monitor_cache_revision


@dataclass(frozen=True)
class Trial:
    plan: journal.Plan
    link: journal.Link
    lesson: journal.Lesson
    observation: journal.Observation
    entry: Expectation
    old: bool | None
    threshold: Decimal
    triggered: bool

    @property
    def effect(self):
        if self.observation.test.direction == "Same direction":
            if self.triggered:
                return {True: "Still caught", False: "Miss prevented", None: "Caught from no rule"}[self.old]
            return {True: "New miss", False: "Still missed", None: "Miss from no rule"}[self.old]
        if self.triggered:
            return "Still reviewed" if self.old else "Extra review"
        return "Review removed" if self.old else "No review"


def replay(plans, latest, entries, draft, context):
    key = draft.ticker, draft.sec_cik
    start, end = _iso_date(draft.start), _iso_date(draft.end)
    earlier = _comparable_estimates(entries, key, start, draft.basis, context["now"])
    by_date = {(r.start, r.end): r for r in earlier if similar_quarter_length(r, start, end)}
    # The same quarter can occur in more than one event. Use the most recent review
    # for the exact question and never fall back to an older one after a correction.
    chosen = {}
    for (ref, identity), lesson in sorted(latest.items(), key=lambda row: _utc_timestamp(row[1].saved_at)):
        if identity != key:
            continue
        plan = plans[ref]
        link = plan.links[plan.identities.index(key)]
        entry = by_date.get((link.start, link.end))
        if entry and (link.test.startswith("Revenue ") and draft.basis in _SALES
                      or link.test.startswith("Net income ") and draft.basis == "NetIncomeLoss"):
            chosen[link.test, link.end] = plan, link, lesson, entry

    rows, held = [], []
    distance = Decimal(draft.review_usd) - Decimal(draft.usd)
    for (test, date), (plan, link, lesson, entry) in sorted(chosen.items()):
        current = journal.observe(plan, link, **context)
        if not current or current.evidence != lesson.evidence:
            held.append((test, date, "Recheck the reviewed filings"))
            continue
        result, issue = evaluate(link, current, (entry,))
        if not result:
            held.append((test, date, issue))
            continue
        cutoff = Decimal(entry.usd) + distance
        actual = current.test.after
        triggered = actual < cutoff if draft.review_when == "Below" else actual > cutoff
        rows.append(Trial(plan, link, lesson, current, entry, result.trigger, cutoff, triggered))
    return tuple(rows), tuple(held)


def _ticket(rows, held, revision, cache, profile):
    return (tuple((row.lesson, row.observation.evidence, row.threshold, row.triggered) for row in rows),
            held, revision, cache, profile.revision)


def still_matches(root, fd, profile, entries, draft, context, now, receipt):
    """Recheck the review history and freshly retained statements under the forecast lock."""
    if not context or monitor_cache_revision(fd, "local") != receipt[3] or profile.revision != receipt[4]:
        return False
    plans, latest, revision = journal.read_tests(fd, profile, now)
    if revision != receipt[2]:
        return False
    key = draft.ticker, draft.sec_cik
    saved = journal.list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1],
                                           project_root=root, limit=journal.MAX_SNAPSHOTS_PER_SCOPE)
    if not saved:
        return False
    fresh = dict(context, now=now, snapshots=journal.quarter_sources({key: saved[0]}, {key: saved}))
    rows, held = replay(plans, latest, entries, draft, fresh)
    return _ticket(rows, held, revision, receipt[3], profile) == receipt


def render_replay(st, root, profile, entries, draft, context):
    if not draft.review_when:
        st.caption("Choose Below or Above and enter a threshold to replay the proposed rule.")
        return ()
    try:
        plans, latest, revision = journal.load_tests(root, profile, context["now"])
        rows, held = replay(plans, latest, entries, draft, context)
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify reviewed challenges for this draft.")
        return ()
    st.markdown("**What would this rule have caught?**")
    st.caption("Apply the draft threshold’s dollar distance from your estimate to each earlier estimate. "
               "Equality does not trigger review. Match issuer, definition, before or during quarter timing "
               "and similar quarter length. Each quarter counts once per question. An extra review could be useful.")
    for question, date, reason in held:
        st.caption(f"{date} · {question} · {reason}")
    if not rows:
        st.caption("No comparable reviewed challenges with verified results for this forecast.")
        return ()
    summary, details = [], []
    for test in sorted({r.link.test for r in rows}):
        group = [r for r in rows if r.link.test == test]
        effects = Counter(r.effect for r in group)
        summary.append((test, len(group), effects["Miss prevented"], effects["New miss"], effects["Extra review"],
                        effects["Review removed"], sum(r.old is None for r in group)))
    columns = ("Earlier challenge", "Quarters", "Misses prevented", "New misses", "Extra reviews",
               "Reviews removed", "No earlier rule")
    st.html(view._wrap(view._table("Proposed review rule by challenge", columns, summary)))
    for row in rows:
        before = {None: "Off", True: "Review", False: "No review"}[row.old]
        details.append((row.link.end, row.link.test, view.exact_usd(row.observation.test.after),
                        before, f"{draft.review_when} {view.exact_usd(row.threshold)}", row.effect))
    columns = ("Quarter", "Test", "Reported", "Original", "Replayed threshold", "Result")
    st.html(view._wrap(view._table("Review rule replay by filing", columns, details)))
    st.caption("Only an existing rule can produce a prevented or new miss. An extra or removed review is a "
               "change on a quarter without the challenge. This replay cannot establish future accuracy.")
    with st.expander("Check reviewed challenges and earlier filings"):
        for row in rows:
            st.text(f"{row.plan.event} · {row.link.test}\n{row.observation.reading}\n"
                    f"Locked {row.entry.saved_at} · {view.exact_usd(Decimal(row.entry.usd))} · "
                    f"{row.entry.test_label() or 'No rule'}\n"
                    f"Reviewed {row.lesson.saved_at} · {row.lesson.note}", width="stretch")
            for end, url in row.observation.test.sources:
                st.link_button(f"{row.link.ticker} · Rule replay · 10-Q ended {end}", url,
                               key=_scope("rule-replay", row.lesson, end))
    return _ticket(rows, held, revision, _monitor_revision(st), profile)
