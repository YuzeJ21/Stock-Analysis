"""Check a prior quarterly rule against the downside replay that could be computed at lock."""
from dataclasses import dataclass, replace
from decimal import Decimal

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_plan_guidance import _retrospective
from src.holdings_quarter_requirements import _bands, _next
from src.holdings_repeat_evidence import Check, totals
from src.holdings_repeat_next import Next, ceiling
from src.holdings_shared_theses import ask_about_results

TITLE = "What the locked review rule caught"


@dataclass(frozen=True)
class Observed:
    test: Next
    model_saved: str
    previous: object
    result: Check

    def assessment(self, guide):
        entry = self.test.entry
        if not guide or guide.withdrawn or not entry.low_usd or Decimal(entry.low_usd) < 0:
            return "Ranges missing"
        actual = self.result.actual
        if entry.range_distance(actual) or not Decimal(guide.low) <= actual <= Decimal(guide.high):
            return "Outside one or both"
        if self.result.closer != "Repeat":
            return "Inside · " + self.result.closer.lower()
        hit = entry.test_result(actual)
        if hit is None:
            return "Inside · no rule"
        return "Inside · triggered" if hit else "Inside · unflagged"

    @property
    def locked(self):
        return self.assessment(guidance._at_lock(self.test.versions, self.test.entry))

    @property
    def before_close(self):
        return self.assessment(self.test.versions[-1] if self.test.versions else None)


def evaluate(case, pace, revised, index, estimates, outlooks):
    """Test only a direct quarter that could have been the next test at the forecast lock."""
    reports = case.year.reports
    if not 1 <= index < len(reports) or revised >= case.target:
        return None
    q, p = reports[index], pace.pairs[index]
    history = reports[:index]
    filed = sum(row.current for row in pace.pairs[:index])
    year = replace(case.year, reports=history, filed=filed)
    versions = [g for g in outlooks if not _retrospective(g)]
    try:
        start, end, entry, guides = _next(year, estimates, versions, q.accepted_at)
        if (not entry or not q.matches(entry) or q.identity != p.prior.identity
                or (start, end) != (q.period.start, q.period.end) or (start, end) != (entry.start, entry.end)
                or q.period.facts["revenue"].definition[1] != entry.basis
                or not max(history[-1].accepted_at, _utc_timestamp(case.saved), p.prior.accepted_at)
                < _utc_timestamp(entry.saved_at) < q.accepted_at):
            return None
        limit = ceiling(replace(case, year=year), revised, p.previous)
    except ValueError:
        return None
    test = Next(start, end, entry, tuple(guides), p.prior, limit)
    return Observed(test, case.saved, history[-1], totals(case, ((q, p),), revised))


def _challenge(st, item, token):
    entry, result = item.test.entry, item.result
    if not (entry.reason and entry.alternative and st.checkbox("Reconsider my two forecast explanations",
                                                              key=token+"-challenge")):
        return
    q, p = result.pairs[0]
    observations, labels = {}, {}
    for code, report, amount in (("A", p.prior, p.previous), ("B", q, p.current)):
        text = f"Reported sales from {report.period.start} to {report.period.end} were {view.exact_usd(amount)}."
        day = report.accepted_at.date()
        observations[code] = day, text, ""
        labels[code] = f"the quarter ended {report.period.end}"
        st.text(f"{code} · Accepted {day} UTC · {text}", width="stretch")
    st.caption("Only these two sales observations and the editable explanations below go to the on-device model "
               "on request. It may select one question or abstain. The rule and its result stay unchanged.")
    ask_about_results(st, token, observations, labels, "Reason for the locked forecast",
                      "Ask this Mac about the sales result", "hp-repeat-observed-question",
                      drafts=(entry.reason, entry.alternative))


def coverage(items):
    rows = tuple(items)
    eligible = [item for item in rows if item.test.entry.review_when and item.locked != "Ranges missing"]
    missing = len(rows) - len(eligible)
    if not eligible:
        return f"No result had both ranges and a rule at lock. Excluded {missing}."
    count = sum(item.locked == "Inside · unflagged" for item in eligible)
    return (f"Of {len(eligible)} results with both ranges and a rule at lock, {count} were closer to the lower "
            f"path, inside both ranges and outside the rule. Excluded {missing} missing a range or rule.")


def render(st, matches, results, estimates, outlooks, revision):
    items, rows = {}, []
    for key, (case, pace) in matches.items():
        for i in range(1, len(case.year.reports)):
            item = evaluate(case, pace, results[key[0]].revised, i, estimates, outlooks)
            if not item:
                continue
            test, result = item.test, item.result
            items[f"{key[0]} · {test.end}"] = item
            rows.append((key[0], test.end, view.exact_usd(result.actual), result.closer, test.original[0],
                         item.locked, test.latest[0], item.before_close))
    if not rows:
        st.caption("Need a lower scenario and an estimate locked after both the model and preceding 10-Q "
                   "were available. Revised models cannot stand in for earlier ones.")
        return
    fields = ("Stock", "Quarter end", "Actual", "Nearer", "Possible at lock", "Actual vs lock",
              "Possible before close", "Actual vs final ranges")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption(coverage(items.values()) +
               " The final comparison uses guidance recorded before the quarter-end date. "
               "This reconstructs what was calculable. It cannot show whether you saw or acted on a result.")
    token = _scope("reported-replay", revision, items)
    selected = st.selectbox("Inspect a reported sales test", tuple(items), key=token+"-choice")
    detail(st, items[selected], _scope(token, selected))


def detail(st, item, token):
    test, result = item.test, item.result
    q, p = result.pairs[0]
    st.text(f"Model saved {item.model_saved} · Preceding filing accepted {item.previous.accepted_at.isoformat()}\n"
            f"Result accepted {q.accepted_at.isoformat()} · Saved path {view.money(result.original)} · "
            f"Lower path {view.money(result.replay)} · Lower nearer through {view.exact_usd(test.maximum)} "
            "in whole cents", width="stretch")
    st.text(test.entry.test_label(result.actual, accepted_at=q.accepted_at) or "No review rule", width="stretch")
    with st.container(horizontal=True):
        for report in (p.prior, item.previous, q):
            st.link_button(f"10-Q · {report.period.end}", report.period.source_url, key=token+report.period.end)
    st.caption(test.entry.range_label or "No personal range")
    _bands(st, test.entry, test.versions, token)
    _challenge(st, item, token)
