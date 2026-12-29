"""Check selected research alternatives against their own latest precommitted questions."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_research_priority as memory, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_events import _market_day


@dataclass(frozen=True)
class Comparison:
    earlier: memory.Priority
    current: tuple | None
    issue: str

    def outcome(self, metric, above):
        if self.issue:
            return "Open"
        before = memory.gap((self.earlier.candidate, self.earlier.holding), metric)
        now = memory.gap(self.current, metric)
        if now is None:
            return "Missing measure"
        if not now:
            return "Tied"
        held = bool(before) and (before > 0) == above
        if (now > 0) == above:
            return "Still met" if held else "Newly met"
        return "No longer met" if held else "Still unmet"

    @property
    def main(self):
        return self.outcome(self.earlier.metric, self.earlier.above)

    @property
    def other(self):
        row = self.earlier
        if not hasattr(row, "counter_metric"):
            return "—"
        return self.outcome(row.counter_metric, row.focus == row.holding.ticker)

    @property
    def order(self):
        changed = self.main in ("Newly met", "No longer met") or self.other == "No longer met"
        return (bool(self.issue), not changed, self.earlier.due, self.earlier.pair)


def _compare(row, records):
    matched, reason = memory.comparable(*(records[key] for key in row.pair))
    if not matched:
        return Comparison(row, None, reason)
    try:
        pair = tuple(memory.basis(k, records[k].statement) for k in row.pair)
    except (ValueError, TypeError, AttributeError):
        return Comparison(row, None, "Check both filing sources and figures.")
    return Comparison(row, pair, memory.comparison_issue(row, pair))


def _movement(comparison, metric):
    old = comparison.earlier.candidate, comparison.earlier.holding
    before = memory.gap(old, metric)
    now = memory.gap(comparison.current, metric)
    index = memory.METRICS.index(metric)
    if now is None:
        return metric, view.pct(before, unit=" pp"), "—", "—", "—", "—"
    left, right = (Decimal(new.values[index]) - Decimal(prior.values[index])
                   for prior, new in zip(old, comparison.current, strict=True))
    return (metric, *(view.pct(x, unit=" pp") for x in (before, left, right, now-before, now)))


def render_priorities(st, root, profile, watchlist, selected, now, prefix):
    scope = _scope(prefix, tuple(selected), "priority-inbox")
    if not st.checkbox("Recheck earlier research priorities for my selection", key=scope):
        return
    try:
        history, revision = memory.load_priorities(root, now)
    except (ValueError, OSError, RecursionError):
        st.caption("Earlier research priorities unavailable. The current comparison remains available.")
        return
    latest = {r.pair: r for r in history if r.candidate.key in selected
              and memory.eligible(r.pair, profile, watchlist)}
    if not latest:
        st.caption("No saved comparison with a current holding for the selected companies.")
        return
    records = dict(selected)
    for _, holding in latest:
        if holding not in records:
            records[holding] = watchlist[holding][2]()
    comparisons = sorted((_compare(r, records) for r in latest.values()), key=lambda c: c.order)
    today = _market_day(now).isoformat()
    rows = []
    for c in comparisons:
        r = c.earlier
        condition = f"{r.metric} · {'above' if r.above else 'below'}"
        other = f"{r.counter_metric} · {c.other}" if hasattr(r, "counter_metric") else "—"
        rows.append((r.candidate.ticker, r.holding.ticker, r.focus, condition, c.main, other,
                     c.issue or c.current[0].end, f"{r.due} · {'Due' if r.due <= today else 'Early'}"))
    fields = ("Candidate", "Holding", "Research first", "Candidate vs holding", "Test", "Other case",
              "New period or gap", "Review ET")
    st.html(view._wrap(view._table("Earlier priorities against new filings", fields, rows)))
    st.caption("Only your selected companies and their saved comparisons with current holdings appear. "
               "The other case asks whether the company you put second remains higher on its separate measure. "
               "A tie meets neither direction. Review dates stay unchanged.")
    token = _scope(scope, revision, comparisons)
    index = st.selectbox("Which earlier priority should I revisit?", range(len(comparisons)),
                         format_func=lambda i: " vs ".join(k[0] for k in comparisons[i].earlier.pair), key=token)
    chosen = comparisons[index]
    r = chosen.earlier
    name, held = r.candidate.ticker, r.holding.ticker
    if not chosen.issue:
        measures = [r.metric] + ([r.counter_metric] if hasattr(r, "counter_metric") else [])
        fields = ("Measure", "Prior gap", f"{name} change", f"{held} change", "Gap change", "Current gap")
        st.html(view._wrap(view._table("What moved the comparison?", fields,
                                      [_movement(chosen, m) for m in measures])))
        st.caption(f"{r.candidate.end} to {chosen.current[0].end} · The gap is {name} minus {held}. "
                   "An increase can come from either company. Changes use displayed values in percentage points.")
    st.button(f"Revisit {name} against {held}", key=_scope(token, r.pair), on_click=st.session_state.update,
              args=({prefix: r.candidate.key, _scope("research-priority", prefix, r.candidate.key): r.holding.key},))
