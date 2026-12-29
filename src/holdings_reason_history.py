"""Search the owner's forecast language and separate repeat errors from hindsight."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_expectations import Expectation, ReportedQuarter
from src.holdings_explanation_search import _terms
from src.holdings_measure_guidance import similar_quarter_length


def _fields(entry):
    return (("Original", entry.reason), ("Alternative", entry.alternative),
            ("Lesson applied", entry.lesson_change), ("Filing review applied", entry.filing_change))


def topics(details):
    uses = defaultdict(set)
    for entry, *_ in details:
        for _, phrase in _fields(entry):
            for word in _terms(phrase):
                uses[word].add((entry.ticker, entry.end))
    return sorted((t for t in uses if len(uses[t]) > 1),
                  key=lambda t: (-len({name for name, _ in uses[t]}), -len(uses[t]), t))


@dataclass(frozen=True)
class Case:
    entry: Expectation
    timing: str
    roles: tuple
    report: ReportedQuarter | None
    pending: bool

    @property
    def gap(self):
        if self.report:
            return self.report.figures[self.entry.basis] - Decimal(self.entry.usd)

    @property
    def outcome(self):
        if self.pending:
            return "Open"
        if self.gap is None:
            return "Unverified"
        return "Estimate high" if self.gap < 0 else "Estimate low" if self.gap > 0 else "Exact"

    @property
    def group(self):
        e = self.entry
        return e.ticker, e.sec_cik, e.basis, self.timing, self.roles


def matches(details, query, current, cutoff):
    wanted = _terms(query)
    if not wanted:
        return []
    cases = []
    for entry, timing, _, quarter in details:
        if _utc_timestamp(entry.saved_at) > cutoff:
            continue
        roles = tuple(label for label, text in _fields(entry) if wanted <= _terms(text))
        if not roles:
            continue
        pending = _iso_date(entry.end) >= cutoff.date()
        verified = None
        if (not pending and quarter and quarter.matches(entry) and not quarter.conflict_message([entry])
                and _utc_timestamp(entry.saved_at) < quarter.accepted_at <= cutoff
                and current((entry.ticker, entry.sec_cik))):
            verified = quarter
        cases.append(Case(entry, timing, roles, verified, pending))
    return sorted(cases, key=lambda c: _utc_timestamp(c.entry.saved_at))


def comparisons(cases):
    """Use the immediately preceding matching period even when a more convenient older result is available."""
    history = defaultdict(list)
    for case in cases:
        entry = case.entry
        prior = max((old for old in history[case.group] if old.entry.end < entry.start),
                    key=lambda old: old.entry.end, default=None)
        history[case.group].append(case)
        if not prior:
            continue
        if not similar_quarter_length(prior.entry, _iso_date(entry.start), _iso_date(entry.end)):
            label = "Different duration"
        elif not prior.report:
            label = "Earlier result unverified"
        elif prior.report.accepted_at >= _utc_timestamp(entry.saved_at):
            label = "Earlier result not public before lock"
        elif not case.report:
            label = "Earlier result public · " + case.outcome
        elif prior.gap and case.outcome == prior.outcome:
            label = "Repeated " + case.outcome.lower()
        elif not case.gap:
            label = "Later exact"
        elif not prior.gap:
            label = "Earlier exact"
        else:
            label = "Miss changed sides"
        yield prior, case, label


def _source(st, case, key):
    entry = case.entry
    st.text(f"{entry.ticker} · {entry.start} to {entry.end} · Locked {entry.saved_at}", width="stretch")
    for label, text in _fields(entry):
        if text:
            st.text(f"{label} · {text}", width="stretch")
    if entry.low_usd:
        st.text(entry.range_label)
    if case.report:
        q = case.report
        amount = q.figures[entry.basis]
        st.text(f"Reported {view.exact_usd(amount)} · Filed minus estimate {view.exact_usd(case.gap, signed=True)}")
        if entry.low_usd:
            st.caption(entry.range_result(amount))
        st.link_button(f"{entry.ticker} · Original 10-Q accepted {q.accepted_at.isoformat()}",
                       q.period.source_url, key=key)


def render(st, details, labels, current, cutoff, selection):
    if not any(any(text for _, text in _fields(row)) for row, *_ in details):
        return
    if not st.checkbox("Where have I used the same reasoning before?", key=selection+"-language"):
        return
    candidates = topics(details)
    st.caption("Search the locked explanations and recorded changes for current holdings. Each search word must "
               "appear in the same field. Common words are ignored. Similar wording can express opposite views.")
    phrase = st.text_input("Search my forecast reasoning", key=selection+"-phrase", max_chars=120).strip()
    if not phrase and candidates:
        phrase = st.selectbox("Repeated terms across companies or quarters", candidates, index=None,
                              key=selection+"-terms")
    if not phrase:
        return
    cases = matches(details, phrase, current, cutoff)
    if not cases:
        st.caption("No matching reasoning. Try a business term such as renewals or capacity.")
        return
    key = _scope(selection, phrase, cases)
    fields = ("Holding", "Quarter end", "Figure", "Lock timing", "Where used", "Expected USD", "Result")
    rows = [(c.entry.ticker, c.entry.end, labels[c.entry.basis], c.timing, " + ".join(c.roles),
             view.exact_usd(Decimal(c.entry.usd)), c.outcome) for c in cases]
    st.html(view._wrap(view._table("My forecasts using this wording", fields, rows)))
    pairs = list(comparisons(cases))
    if pairs:
        fields = ("Holding", "Figure", "Earlier end", "Earlier result", "Next end", "Next result", "At the next lock")
        rows = [(c.entry.ticker, labels[c.entry.basis], old.entry.end, old.outcome, c.entry.end, c.outcome, label)
                for old, c, label in pairs]
        st.html(view._wrap(view._table("Could I have known about an earlier miss?", fields, rows)))
        st.caption("Compare successive matches for one issuer, measure, lock timing and use of the term. "
                   "Periods may have gaps. A repeat requires similar quarter lengths and an earlier original "
                   "filing accepted before the next lock. Public availability cannot show whether you read it "
                   "or why the next forecast missed.")
    choices = [f"{c.entry.ticker} · {c.entry.end} · {labels[c.entry.basis]}" for c in cases]
    index = st.selectbox("Inspect the original reasoning", range(len(cases)), index=len(cases)-1,
                         format_func=choices.__getitem__, key=key+"-pick")
    case = cases[index]
    prior = next((old for old, new, _ in pairs if new is case), None)
    if prior:
        _source(st, prior, key+"-earlier")
    _source(st, case, key+"-current")
    st.button("Open this saved quarter", key=key+"-open", on_click=st.session_state.__setitem__,
              args=(selection, f"{case.entry.ticker} · {case.entry.end}"))
