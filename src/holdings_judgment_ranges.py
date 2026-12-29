"""Confront an owner's explanation with the amounts predicted before the result."""
from dataclasses import dataclass
from decimal import localcontext

from src import holdings_passage_review as local, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_explanation_ranges import _label
from src.holdings_judgment_history import _matches, detail, trace


@dataclass(frozen=True)
class Review:
    plan: journal.RangeInvestigation
    decision: journal.Judgment
    link: journal.Link
    pair: journal.Predictions
    result: journal.Observation | None
    actual: str
    fit: str

    @property
    def kept(self):
        return self.decision.position == journal.JUDGMENTS[0]

    @property
    def question(self):
        if self.fit.startswith("Unknown"):
            return "Recheck evidence"
        if self.kept and self.fit == "Alternative only":
            return "Kept despite alternative fit"
        if self.fit == "Neither":
            return "Outside both ranges"
        if self.fit == "Both":
            return "No distinction"
        if self.fit == "Original only" and self.decision.position == journal.JUDGMENTS[1]:
            return "Revised despite original fit"
        return "Review reasoning"

    @property
    def gap(self):
        """Distance outside the original interval, preserving sign and the filed precision."""
        if self.fit.startswith("Unknown"):
            return None
        a, b, _, _ = self.pair.values
        value = self.result.test.after
        with localcontext() as ctx:
            ctx.prec = 96
            return value - min(b, max(a, value))


def assess(plan, decision, context, *, observation=None):
    if (not isinstance(plan, journal.RangeInvestigation) or not isinstance(decision, journal.Judgment)
            or journal.reference(plan) != decision.plan or decision.identity not in plan.identities
            or _utc_timestamp(decision.saved_at) > context["now"]):
        return
    index = plan.identities.index(decision.identity)
    link, pair = plan.links[index], plan.predictions[index]
    result = observation or journal.observe(plan, link, **context)
    if not _matches(result, decision, link, context):
        return Review(plan, decision, link, pair, None, "—", "Unknown · recheck evidence")
    actual, fit = pair.assess(link, result.test)
    return Review(plan, decision, link, pair, result, actual, fit)


def _question(row):
    if row.fit == "Neither":
        return "Both ranges missed. Which omitted driver could explain the result?"
    if row.fit == "Both":
        return "The ranges overlapped here. Which independent measure could distinguish the two explanations?"
    if row.kept and row.fit == "Alternative only":
        return "What independent evidence justified keeping your view when only the alternative range fit?"
    if row.question == "Revised despite original fit":
        return "What changed outside this measure to justify revising your explanation?"
    return "What would make you change your mind if the same pattern appeared next quarter?"


def _ranges(st, row):
    a, b, c, d = row.pair.values
    st.text(f"Predictions saved {row.plan.saved_at} · {_label(row.link, row.pair.basis)}\n"
            f"Original · {a:,f} to {b:,f}\nAlternative · {c:,f} to {d:,f}\n"
            f"Verified result · {row.actual} · {row.fit}", width="stretch")
    if row.gap is not None:
        st.text(_question(row), width="stretch")


def _ask(st, row, follow, context, scope):
    cases = [(row.link, row.result)]
    if follow and not follow.issue:
        cases.append((follow.follow.links[0], follow.after))
    material = {}
    for code, (link, result) in zip("AB", cases):
        anchor = original_period_filing(context["inventories"][link.identity], link.end)
        if not anchor:
            return
        stamp = _utc_timestamp(anchor["accepted_at"])
        text = f"{result.test.intervals} · {result.test.result}"
        material[code] = stamp.date(), text, ""
        st.text(f"{code} · Accepted {stamp.date()} UTC · {text}", width="stretch")
    token = _scope(scope, material, tuple(r.evidence for _, r in cases))
    st.caption("Optional on-device review uses the two original explanations and the dated results above. "
               "It excludes your judgment, notes, forecasts and links. The Mac may abstain. No cloud fallback.")
    state = "hp-range-memory"
    if st.button("Ask this Mac for a counterquestion", key=token+"-ask"):
        st.session_state[state] = token, local.select_passage(row.plan.event, row.plan.question, material)
    ticket, choice = st.session_state.get(state, (None, None))
    if ticket != token:
        return
    if isinstance(choice, tuple) and choice[0] in material and choice[1] in local._TESTS:
        label, angle = choice
        st.text(f"Question for result {label} · {material[label][0]}\n" + "\n".join(local._TESTS[angle]), width="stretch")
        for end, url in cases["AB".index(label)][1].test.sources:
            st.link_button(f"Inspect result {label} · 10-Q · {end}", url, key=_scope(token, end, label))
    else:
        st.caption(local._HOLDS.get(choice, local._HOLDS["unavailable"]))


def review_judgments(st, plans, latest, context, scope, profile):
    candidates = [(plans[ref], d) for (ref, _), d in latest.items()
                  if isinstance(d, journal.Judgment) and isinstance(plans.get(ref), journal.RangeInvestigation)]
    if not candidates or not st.checkbox("Which judgments went against my predictions?", key=scope+"-ranges"):
        return
    rows = [r for plan, decision in candidates if (r := assess(plan, decision, context))]
    if not rows:
        return
    rows.sort(key=lambda r: (r.kept and r.fit == "Alternative only", r.gap is not None,
                             _utc_timestamp(r.decision.saved_at)), reverse=True)
    known = [r for r in rows if r.kept and r.gap is not None]
    contrary = [r for r in known if r.fit == "Alternative only"]
    quarters = {(r.link.identity, r.link.end) for r in contrary}
    st.text(f"Kept when only the alternative fit · {len(contrary)} of {len(known)} verified kept views · "
            f"{len(quarters)} distinct company quarters\n"
            f"Unknown across all judgments · {sum(r.gap is None for r in rows)}", width="stretch")
    fields = ("Holding", "Quarter end", "My judgment", "Reported", "Which fit?", "Review")
    table = [(r.link.ticker, r.link.end, r.decision.position, r.actual, r.fit, r.question) for r in rows]
    st.html(view._wrap(view._table("My judgments and original predictions", fields, table)))
    st.caption("Each decision uses the latest review of its own test. Multiple tests may share a filing. "
               "Reporting inside a range cannot establish the cause, a mistake or bias. A revision may be a third view.")
    token = _scope(scope, tuple((r.decision, r.fit) for r in rows))

    def label(i):
        row = rows[i]
        return f"{row.link.ticker} · {row.link.end} · {row.question} · Reviewed {row.decision.saved_at}"

    row = rows[st.selectbox("Inspect reasoning against predictions", range(len(rows)), format_func=label, key=token)]
    decision = row.decision
    key = _scope(token, decision)
    st.text(f"Original · {row.plan.event}\nAlternative · {row.plan.question}\n"
            f"My decision · {decision.saved_at} · {decision.position}\n{decision.reason}\n"
            f"Next check · {decision.note}", width="stretch")
    if decision.revised:
        st.text(f"Revised explanation · {decision.revised}", width="stretch")
    _ranges(st, row)
    if row.gap is not None:
        for end, url in row.result.test.sources:
            st.link_button(f"Original comparison · {row.link.ticker} · 10-Q · {end}", url, key=_scope(key, end))
        follow = trace(plans, latest, decision, context)
        if follow:
            detail(st, follow, _scope(key, "follow"))
        _ask(st, row, follow, context, key)
    if st.button("Open the investigation behind this judgment", key=key+"-open"):
        st.session_state["hp-portfolio-focus"] = profile.revision, decision.plan, decision.identity
        st.rerun()


def replay_draft(st, case, context, proposed):
    if not case.verified:
        return
    row = assess(case.plan, case.lesson, context, observation=case.current)
    if not row:
        return
    _ranges(st, row)
    if not row.gap or not proposed or not case.eligible:
        return
    if row.pair.basis != proposed.basis:
        st.caption("The proposed and earlier reporting definitions differ. No miss is carried forward.")
        return
    a, b, _, _ = proposed.values
    with localcontext() as ctx:
        ctx.prec = 96
        level = (a if row.gap < 0 else b) + row.gap
    if case.link.test.startswith("Revenue ") and level < 0:
        st.caption("Repeating the miss would imply negative revenue. No amount is transferred.")
        return
    margin = case.link.test.startswith("Operating margin ")
    unit = "percentage points" if margin else "USD"
    value = f"{level:,.6f}%" if margin else view.exact_usd(level)
    st.text(f"If the same miss repeated · {row.gap:+,.6f} {unit} beyond the corresponding edge of "
            f"your new original range · {value} · {proposed.fit(level, level)}", width="stretch")
    st.caption("A sensitivity using the same absolute miss. The business scale, mix or explanation could have "
               "changed. The new predictions remain yours to set.")
