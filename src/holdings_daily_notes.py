"""Reopen a dated interpretation when the first later 10-Q can be checked, even after prices expire."""
from dataclasses import dataclass

from src import holdings_gap_evidence as evidence, holdings_gap_memory as memory
from src.holdings_business_history import _scope
from src.holdings_daily_session import Question
from src.holdings_drivers import _displayed_evidence
from src.holdings_hypothesis_store import load_hypotheses
from src.holdings_hypothesis_ui import _current_groups


@dataclass(frozen=True)
class Target:
    keys: tuple
    hypothesis: str
    saved: str
    filed: tuple
    version: str
    receipt: str

    @property
    def route(self):
        return {"hp-section": "Financials", "hp-pair-evidence": self}

    @property
    def title(self):
        names = " / ".join(k[0] for k in self.keys)
        return f"Revisit {names} after a filing · Note from {self.saved}"

    def reading(self):
        detail = (f"First later 10-Q checked for {', '.join(self.filed)}. Compare your earlier interpretation "
                  "with the operating tests. Historical price observations have not been rechecked.")
        return Question.build(("pair-evidence", self.keys, self.hypothesis), self.version, self.title, detail,
                              "Inspect this note and its filings", holdings=tuple(k[0] for k in self.keys),
                              **self.route)


def _signature(answer):
    if answer:
        return answer.facts, tuple((r.period.start, r.period.end, r.period.source_url, r.accepted_at)
                                   for r in answer.reports)


def current_pairs(profile, summaries, rows, notes):
    held = {p.identity for p in profile.positions}
    groups = _current_groups(rows, lambda q: _displayed_evidence(q, held, summaries))
    current = {g.saved_at: g for g, _, match in groups if g == match and all(x.identity in held for x in g.links)}
    latest = {r.key: r for r in notes}
    for note in reversed(notes):
        group = current.get(note.hypothesis)
        if group is None or note != latest[note.key]:
            continue
        pair = tuple(x for x in group.links if x.ticker in (note.left, note.right))
        if len(pair) == 2:
            yield group, note, pair


def _available(profile, root, summaries, watchlist, now):
    if not profile.confirmed or profile.unmatched or len(summaries) < 2:
        return
    notes, _ = memory.history(root)
    if not notes:
        return
    rows, _ = load_hypotheses(root)
    for group, note, pair in current_pairs(profile, summaries, rows, notes):
        results = tuple(tuple(_signature(a) for a, _ in evidence.readings(x, note, watchlist, now)) for x in pair)
        filed = tuple(x.ticker for x, (_, after) in zip(pair, results, strict=True) if after)
        if filed:
            version = _scope(group, note, results)
            cue = Target(tuple(x.identity for x in pair), note.hypothesis, note.saved_at, filed, version,
                         _scope(profile.revision, version))
            yield cue, group, note


def discover(profile, root, summaries, watchlist, now):
    return tuple(cue for cue, _, _ in _available(profile, root, summaries, watchlist, now))


def render_focus(st, target, profile, root, summaries, watchlist, now):
    try:
        match = next(((g, n) for cue, g, n in _available(profile, root, summaries, watchlist, now)
                      if target == cue), None)
    except (OSError, ValueError, RecursionError):
        match = None
    if not match:
        st.session_state.pop("hp-pair-evidence", None)
        st.warning("The note, business links or filing evidence changed. Reopen Daily research.")
        return
    group, note = match
    st.button("Return to Financials", key=target.receipt+"-close", on_click=st.session_state.pop,
              args=("hp-pair-evidence", None))
    memory._show(st, note, "Historical interpretation")
    st.caption("The original price observations are shown as saved. They have not been checked again. "
               "Joint price moves cannot establish a business cause.")
    st.text(group.event, width="stretch")
    for link in group.links:
        if link.identity in target.keys:
            st.text(f"{link.ticker} · {link.role}\n{link.test}", width="stretch")
    evidence.render(st, group, [note], watchlist, now, target.receipt, focused=True, root=root)
