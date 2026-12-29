"""Follow business questions against a private, explicitly chosen comparison point."""
from dataclasses import dataclass, replace
from hashlib import sha256

from src import holdings_question_history as store, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_business_question import answer, parse
from src.holdings_business_review import _company
from src.holdings_hypothesis_ui import _monitor_revision

_ERRORS = (OSError, ValueError, RecursionError)


def snapshot(results):
    """Omit check timestamps, unrelated figures, position sizes and free text."""
    out = []
    for key, row in sorted(results.items()):
        sources = tuple((q.period.start, q.period.end, q.period.accession, q.period.source_url,
                         q.accepted_at.isoformat()) for q in row.reports)
        evidence = sha256(repr((sources, row.facts, row.issue)).encode()).hexdigest()
        end = row.reports[-1].period.end if row.reports else ""
        out.append(store.Result(*key, row.status, end, evidence))
    return tuple(out)


def _change(before, after):
    if before is None:
        return "Added holding"
    if after is None:
        return "No longer held"
    if before.status != after.status:
        return f"{before.status} → {after.status}"
    if before.end and after.end and after.end > before.end:
        return "New quarter"
    if before.end and after.end and after.end < before.end:
        return "Earlier quarter · Check coverage"
    return "Evidence changed"


@dataclass(frozen=True)
class Change:
    original: store.Follow
    current: tuple
    rows: tuple
    kept: tuple = ()

    @property
    def reason(self):
        changes = [f"{key[0]} · {description}" for key, _, _, description in self.rows]
        if self.kept:
            names = ", ".join(dict.fromkeys(ticker for ticker, _, _ in self.kept))
            changes.insert(0, f"{names} · Check a challenge to an explanation you kept")
        return " · ".join(changes)

    @property
    def evidence(self):
        return (self.original, self.current, self.kept) if self.kept else (self.original, self.current)

    def ticket(self, revision):
        return _scope("follow", revision, *self.evidence)

    def route(self, revision):
        return {"hp-section": "Business review", _scope("business-question", revision): True,
                "hp-follow-focus": (self.original.question, self.ticket(revision), self.kept)}


def compare(original, current):
    old = {r.identity: r for r in original.results}
    new = {r.identity: r for r in current}
    changes = []
    for key in sorted(old.keys() | new.keys()):
        left, right = old.get(key), new.get(key)
        if left != right:
            changes.append((key, left, right, _change(left, right)))
    return Change(original, current, tuple(changes))


def daily_changes(root, profile, context, *, overlaps=None):
    active, _ = store.active(root)
    if not active:
        return ()
    companies = {}
    for p in profile.positions:
        k = p.identity
        companies[k] = _company(context["issuers"][k], context["snapshots"].get(k), context["inventories"].get(k),
                                context["checks"].get(k, {}), context["coverage"].get(k), (), (), context["now"])
    cues, observations, decisions = [], {}, None
    current = {key: {} for key in companies}
    for baseline in active.values():
        parsed = parse(baseline.question)
        results = {k: answer(c, parsed, context["inventories"].get(k), context["incomplete"])
                   for k, c in companies.items()}
        change = compare(baseline, snapshot(results))
        if overlaps is not None:
            for result in change.current:
                current[result.identity][baseline.question] = result
        if change.rows:
            if any(old and new and new.status != "Unknown" for _, old, new, _ in change.rows):
                from src import holdings_portfolio_tests as journal, holdings_question_memory as memory
                if decisions is None:
                    try:
                        decisions = journal.load_tests(root, profile, context["now"])[:2]
                    except _ERRORS:
                        decisions = ({}, {})
                cases, _ = memory.compare(*decisions, parsed, results, context, observations=observations)
                change = replace(change, kept=memory.challenged(cases, change.rows))
            cues.append(change)
    if overlaps is not None and cues and len(active) > 1:
        from src.holdings_daily_overlap import finding
        for key, rows in current.items():
            if item := finding(key, active, rows, profile.revision):
                overlaps.append(item)
    return tuple(sorted(cues, key=lambda c: not c.kept))


def begin(st, root, profile, field):
    focus = st.session_state.pop("hp-follow-focus", None)
    try:
        active, revision = store.active(root)
    except _ERRORS:
        st.warning("Followed questions unavailable. You can still check the current filings.")
        return None, focus
    def choose(question):
        st.session_state[field] = question
        st.session_state[_scope(field, "overlap", revision)] = False

    if focus:
        choose(focus[0])
    if active:
        with st.expander("My followed questions"):
            for q in sorted(active):
                st.button(q, key=_scope("followed", profile.revision, q), on_click=choose, args=(q,))
    return (active, revision), focus


def _show(st, change):
    rows = []
    for key, old, new, reason in change.rows:
        def cell(item):
            return (f"{item.status} · {item.end or 'No pair'}" if item else "Outside portfolio")
        same_name = any(k[0] == key[0] and k != key for k, *_ in change.rows)
        name = f"{key[0]} · {key[1]}" if same_name else key[0]
        rows.append((name, cell(old), cell(new), reason))
    fields = ("Holding", "At comparison", "Current", "Change")
    st.html(view._wrap(view._table("Changes since following this question", fields, rows)))
    st.caption("A new or removed holding changes coverage. A missing comparison leaves the answer open. "
               "The saved comparison changes only when you explicitly replace it.")


def controls(st, root, profile, parsed, results, saved, focus, context):
    if not saved:
        return not focus
    active, revision = saved
    question = store.canonical(parsed)
    baseline = active.get(question)
    current = snapshot(results)
    change = compare(baseline, current) if baseline else None
    if focus and len(focus) == 3 and focus[2] and change:
        from src import holdings_portfolio_tests as journal, holdings_question_memory as memory
        try:
            decisions = journal.load_tests(root, profile, context["now"])[:2]
            cases, _ = memory.compare(*decisions, parsed, results, context)
            change = replace(change, kept=memory.challenged(cases, change.rows))
        except _ERRORS:
            st.warning("Cannot verify this judgment. Reopen the question from Daily research.")
            return False
    if focus and (not change or not change.rows or focus != (question, change.ticket(profile.revision), change.kept)):
        st.warning("That comparison changed. Reopen the question from Daily research to see the current evidence.")
        return False
    if baseline:
        st.caption(f"Saved comparison · {baseline.saved_at[:19]} UTC")
        if change.rows:
            _show(st, change)
        else:
            st.caption("All answers match the saved comparison.")
    cache = _monitor_revision(st)
    token = _scope("follow-control", profile.revision, revision, cache, question, current)
    st.caption("Following saves the standardized question, company identifiers, result labels, dates and evidence "
               "fingerprints privately. It saves no amounts, explanations or model answers. Changes appear in "
               "Daily research when opened. Stopping preserves earlier comparisons.")
    update = None
    if not baseline or change.rows:
        action = "Use current answers as comparison" if baseline else "Follow this question privately"
        if st.button(action, key=token+"-save"):
            update = current
    if baseline and st.button("Stop following this question", key=token+"-stop"):
        update = ()
    if update is not None:
        try:
            store.save(root, profile.revision, revision, cache, question, update)
        except _ERRORS:
            st.warning("The saved comparison or portfolio could not be verified. Reopen the question before saving.")
        else:
            st.rerun()
    return True
