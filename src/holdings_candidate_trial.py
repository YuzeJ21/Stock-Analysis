"""Follow an earlier business screen through the next complete pair of releases."""
from dataclasses import dataclass
from itertools import pairwise

from src import holdings_candidate_criteria as store, holdings_research_priority as memory, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_candidate_changes import _score

_OUTCOMES = {("Meets", "Meets"): "Still meets", ("Meets", "Below"): "Fell below",
             ("Below", "Meets"): "Recovered", ("Below", "Below"): "Still below"}


@dataclass(frozen=True)
class Trial:
    start: tuple
    follow: tuple
    rule: store.Criteria | None
    issue: str

    def scores(self, rule):
        return _score(rule, self.start), _score(rule, self.follow)

    @property
    def result(self):
        return self.issue or _OUTCOMES.get(self.scores(self.rule), "Incomplete evidence")


def trials(pairs, history, now):
    """Use only adjacent verified periods, retaining unscorable transitions for inspection."""
    for follow, start in pairwise(pairs):
        initial = [_utc_timestamp(b.accepted) for b in start]
        final = [_utc_timestamp(b.accepted) for b in follow]
        if max(final) > now or max(initial) >= min(final):
            yield Trial(start, follow, None, "No separate later release")
            continue
        earlier = next((c for c in reversed(history) if _utc_timestamp(c.saved_at) < min(initial)), None)
        yield Trial(start, follow, earlier, "" if earlier else "No criteria saved before both filings")


def _detail(st, trial, current, token):
    def fmt(value):
        return view.pct(value, unit=" pp") if value is not None else "—"

    then, today = trial.rule.compare(None), current.compare(None)
    rows = []
    for name in memory.METRICS:
        if name not in then and name not in today:
            continue
        original = then[name][1] if name in then else None
        revised = today[name][1] if name in today else None
        a, b = (memory.gap(pair, name) for pair in (trial.start, trial.follow))
        outcome = ("Unused" if original is None else "Missing" if b is None else
                   "Meets" if b >= original else "Below")
        rows.append((name, fmt(original), fmt(a), fmt(b), outcome, fmt(revised)))
    fields = ("Measure", "Saved minimum", "Initial gap", "Next gap", "Next vs saved", "Current minimum")
    st.html(view._wrap(view._table("Which business tests held up?", fields, rows)))
    st.caption(f"Criteria saved {trial.rule.saved_at} · Candidate minus holding in percentage points. "
               "A dash means an unused limit or missing measure. One known miss fails a screen.")
    with st.expander("Inspect both sets of filing dates and sources"):
        for pair in (trial.start, trial.follow):
            for b in pair:
                st.caption(f"{b.ticker} · {b.definition} · {b.form} accepted {b.accepted}")
                for start, end, url in ((b.start, b.end, b.source), (b.prior_start, b.prior_end, b.prior_source)):
                    st.link_button(f"{b.ticker} · {start} to {end}", url, key=_scope(token, b.key, b.end, end))


def render(st, root, pairs, current, now, token):
    try:
        history, revision = store.history(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify private criteria. Earlier screens are unavailable.")
        return
    if not history:
        st.caption("Save your criteria before the next pair of filings to follow the same test over time.")
        return
    results = [t for group in pairs.values() for t in trials(group, history, now)]
    if not results:
        st.caption("Following a saved screen requires two consecutive matched periods.")
        return
    rows, inspect = [], {}
    held = lost = unresolved = 0
    for t in results:
        a, b = t.start
        first, last = t.scores(t.rule)
        if first == "Meets":
            held += last == "Meets"
            lost += last == "Below"
            unresolved += last == "Unknown"
        if t.rule:
            inspect[f"{a.ticker} vs {b.ticker} · {a.end} → {t.follow[0].end}"] = t
        rows.append((a.ticker, b.ticker, a.end, t.follow[0].end, t.rule.saved_at[:10] if t.rule else "—",
                     " → ".join((first, last)) if t.rule else "—", t.result, " → ".join(t.scores(current))))
    fields = ("Candidate", "Holding", "Start", "Next", "Saved UTC", "Saved test", "Outcome", "Today's test")
    st.html(view._wrap(view._table("Did my earlier criteria hold up at the next filing?", fields, rows)))
    st.caption(f"Initially met the saved criteria · {held} still met them, {lost} fell below, {unresolved} unknown. "
               "Each row uses the last criteria saved before either initial filing. Both reports must precede "
               "either next release. Today's business tests are shown separately. These are overlapping comparisons "
               "for companies selected today. They do not establish historical holdings, exposure or returns.")
    if inspect:
        choice = st.selectbox("Review an earlier screen", list(inspect), index=None,
                              key=_scope(token, "trial", revision, tuple(inspect)))
        if choice:
            _detail(st, inspect[choice], current, _scope(token, "trial-sources", choice))
