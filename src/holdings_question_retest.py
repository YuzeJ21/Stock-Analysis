"""Turn retrospective evidence into a separate prospective investigation on explicit approval."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from src import holdings_portfolio_tests as journal
from src.company_operating_metrics import _same_year_interval
from src.holdings_expectations import ReportedQuarter
from src.holdings_business_history import _scope
from src.holdings_business_question import answer
from src.holdings_business_review import _company
from src.holdings_explanation_ranges import enter_ranges
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_portfolio_test_ui import _interval
from src.holdings_release_claims import YEAR_OVER_YEAR
from src.holdings_thesis_filings import filing_prediction, measure_pair
from src.reported_earnings import _adjacent_quarters


@dataclass(frozen=True)
class Baseline:
    report: ReportedQuarter
    subject: str
    basis: str
    value: Decimal

    @property
    def label(self):
        q = self.report.period
        unit = "%" if self.subject == "operating margin" else " USD"
        return (f"Baseline · {q.start} to {q.end} · {self.subject} {self.value:,f}{unit} · "
                f"{self.basis} · 10-Q {q.accession} · Accepted {self.report.accepted_at.isoformat()}")


def baseline(company, link, now):
    if company.key != link.identity or not company.latest or link.start <= company.latest.period.end:
        return
    subject, _, window = filing_prediction(link.test)
    aligned = _same_year_interval if window == YEAR_OVER_YEAR else _adjacent_quarters
    future = SimpleNamespace(start=link.start, end=link.end, currency="USD", kind="quarterly")
    matches = [r for _, r, issue in company.reports if r and not issue and r.identity == link.identity
               and aligned(r.period, future) and r.accepted_at < now]
    if len(matches) != 1:
        return
    report = matches[0]
    values = measure_pair(subject, report, report)
    if not values:
        return
    basis, amount, _ = values
    basis = basis or "NetIncomeLoss"
    if basis not in report.conflicts and (subject != "operating margin" or "operating_income" not in report.conflicts):
        return Baseline(report, subject, basis, amount)


def save(root, profile, revision, cache, item, parsed, event, alternative, link, base, predictions, due, context,
         comparison):
    """Re-read the judgment, earlier result, latest answer and future comparator under one journal lock."""
    from src.holdings_challenge_switch import reference
    def build(fd, now):
        key = item.link.identity
        ref = journal.reference(item.decision)
        parent, decision, active = journal.judgment_version(fd, ref, key, now)
        if (not active or parent != item.plan or decision != item.decision or decision.follow_up
                or decision.position != journal.JUDGMENTS[0] or link.identity != key
                or not set(parent.identities) <= {p.identity for p in profile.positions}
                or journal.monitor_cache_revision(fd, "local") != cache
                or event.casefold() == alternative.casefold()):
            raise ValueError(journal._BAD)
        checked = journal._verified_context(root, parent, item.link, item.original, context, now)
        inventory = checked["inventories"][key]
        company = _company(checked["issuers"][key], checked["snapshots"][key], inventory,
                           checked["checks"].get(key, {}), checked["coverage"].get(key), (), (), now)
        current = answer(company, parsed, inventory, checked["incomplete"])
        fresh = baseline(company, link, now)
        if (current.issue or current != item.answer or not fresh or fresh != base
                or reference(company, item.link, link, now) != comparison
                or any(p.basis != fresh.basis for p in predictions)):
            raise ValueError(journal._BAD)
        opening = (f"Kept {decision.saved_at} · {parent.event}", f"Earlier alternative · {parent.question}",
                   f"Earlier test · {item.link.test} · {item.outcome}", decision.reading,
                   *(f"{q.period.start} to {q.period.end} · 10-Q {q.period.accession} · Accepted "
                     f"{q.accepted_at.isoformat()}" for q in current.reports),
                   item.latest.statement, fresh.label)
        args = (event, alternative, (link,), due.isoformat(), ref, now.isoformat(), opening)
        new = journal.RangeInvestigation(*args, predictions) if predictions else journal.Investigation(*args)
        return new, new
    return journal._append(root, profile.revision, revision, build)


def render_retest(st, item, company, parsed, context, root, profile, revision, plans, scope):
    previous = journal.reference(item.decision)
    saved = [p for p in plans.values() if isinstance(p, journal.Investigation) and p.source == previous]
    for plan in saved:
        link = plan.links[0]
        st.button(f"Open later test · {link.ticker} · {link.end} · Saved {plan.saved_at[:19]} UTC",
                  key=_scope(scope, plan, "open"), on_click=st.session_state.__setitem__,
                  args=("hp-portfolio-focus", (profile.revision, journal.reference(plan), link.identity)))
    if not st.checkbox("Set a new test from this judgment", key=scope+"-new"):
        return
    st.caption("Start from your two earlier explanations. Edit either for this new test. The earlier judgment "
               "and retrospective comparison stay separate. Use a future quarter with a direct 10-Q.")
    event = st.text_input("Explanation to test now", value=item.plan.event, max_chars=240, key=scope+"-event").strip()
    alternative = st.text_input("Alternative to test now", value=item.plan.question, max_chars=240,
                                key=scope+"-other").strip()
    start, end = _interval(st, "New test", context["now"], scope)
    test = st.selectbox("Which result would challenge the new explanation?", journal.CONDITIONS,
                        index=None, key=scope+"-test")
    if not event or not alternative or event.casefold() == alternative.casefold():
        st.caption("Enter two distinct explanations.")
        return
    if not test or not start or not end:
        return
    link = journal.Link(*company.key, "Company under review", test, start.isoformat(), end.isoformat())
    base = baseline(company, link, context["now"])
    if not base:
        st.caption("Choose a future period and measure with a comparable, already filed 10-Q.")
        return
    token = _scope(scope, event, alternative, link, base, revision)
    from src.holdings_challenge_switch import reference, render
    comparison = reference(company, item.link, link, context["now"])
    if not comparison:
        st.text(base.label, width="stretch")
        st.link_button("Check the new comparison quarter", base.report.period.source_url, key=token+"-baseline")
    predictions = ()
    if st.checkbox("Record competing ranges for the new test", key=token+"-range"):
        predictions = enter_ranges(st, (base.basis,), (link,), token)
        if not predictions:
            return
    render(st, item.link, link, comparison, token, predictions[0] if predictions else None)
    due = st.date_input("Review the new evidence on (ET)", value=None, min_value=end+timedelta(days=1),
                        key=token+"-due")
    if not due:
        return
    cache = _monitor_revision(st)
    receipt = _scope(token, due, predictions, cache, comparison)
    approved = st.checkbox("I reviewed the new explanations, filings and test", key=receipt+"-confirm")
    if st.button("Save as a new investigation", disabled=not approved, key=receipt+"-save") and approved:
        try:
            plan = save(root, profile, revision, cache, item, parsed, event, alternative, link, base, predictions,
                        due, context, comparison)
        except (ValueError, OSError, RecursionError):
            st.warning("Cannot verify this new test. Check the latest judgment, dates, filings and existing tests.")
            return
        st.session_state["hp-portfolio-focus"] = profile.revision, journal.reference(plan), link.identity
        st.session_state["hp-investigation-saved"] = True
        st.rerun()
