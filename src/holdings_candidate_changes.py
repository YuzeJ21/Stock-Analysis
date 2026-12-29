"""Separate new business evidence from a changed research filter for the same two issuers."""
from decimal import Decimal

from src import holdings_candidate_criteria as store, holdings_research_priority as memory, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope


def _score(criteria, pair):
    if not criteria or not pair:
        return "Unknown"
    checks = criteria.compare(pair).values()
    if any(value is not None and value < low for value, low in checks):
        return "Below"
    return "Unknown" if any(value is None for value, _ in checks) else "Meets"


def _explain(scores):
    past, filings, limits, current = scores
    if "Unknown" in scores:
        return "Incomplete comparison"
    if past == current:
        if limits != past or filings != past:
            return "Same result but sensitive to the combination"
        return "Same result in all four cases"
    if filings == limits == current:
        return "Either change alone"
    if filings == current:
        return "New filings alone suffice"
    if limits == current:
        return "New criteria alone suffice"
    return "Both changes needed"


def compare(previous, pair, thresholds, criteria):
    """Do not backdate today's rules or mistake a correction for a later result."""
    earlier = previous.candidate, previous.holding
    saved = next((item for item in reversed(thresholds)
                  if _utc_timestamp(item.saved_at) < _utc_timestamp(previous.saved_at)), None)
    issue = memory.comparison_issue(previous, pair) if pair != earlier else ""
    checked = None if issue else pair
    scores = (_score(saved, earlier), _score(saved, checked), _score(criteria, earlier), _score(criteria, checked))
    note = issue or ("No earlier criteria on file" if not saved else _explain(scores))
    return saved, scores, note


def _details(st, previous, pair, saved, criteria, token):
    old = previous.candidate, previous.holding
    st.text(f"Research first · {previous.focus} · Saved {previous.saved_at}\n{previous.why}", width="stretch")
    if previous.lesson:
        st.text(f"Earlier lesson · {previous.lesson}", width="stretch")
    if saved:
        st.caption(f"Earlier business criteria saved {saved.saved_at}")
    if pair != old and memory.comparison_issue(previous, pair):
        pair = None

    def value(number):
        return view.pct(Decimal(number), unit=" pp") if number is not None and number != "" else "—"

    rows = []
    for i, label in enumerate(memory.METRICS):
        low = saved.minimums[i] if saved else ""
        high = criteria.minimums[i]
        if not (low or high):
            continue
        changes = []
        for j in range(2):
            before, after = old[j].values[i], pair[j].values[i] if pair else None
            changes.append(value(Decimal(after) - Decimal(before)) if None not in (before, after) else "—")
        rows.append((label, value(low), value(high), value(memory.gap(old, label)),
                     value(memory.gap(pair, label)) if pair else "—", *changes))
    fields = ("Measure", "Earlier minimum", "Current minimum", "Earlier gap", "Current gap",
              previous.candidate.ticker + " change", previous.holding.ticker + " change")
    st.html(view._wrap(view._table("Changes behind the research filter", fields, rows)))
    st.caption("Gaps are candidate minus holding. The last two columns show how each company's reported measure "
               "changed between reviews, in percentage points. A dash indicates an unused limit or missing evidence.")
    with st.expander("Check the earlier filing pairs"):
        for item in old:
            st.caption(f"{item.ticker} · {item.form} · {item.definition} · Accepted {item.accepted}")
            for end, url in ((item.prior_end, item.prior_source), (item.end, item.source)):
                st.link_button(f"{item.ticker} · Earlier review · {end}", url, key=_scope(token, item.key, end))


def render_changes(st, root, holding, pairs, criteria, now, token):
    try:
        history, _ = memory.load_priorities(root, now)
        thresholds, _ = store.history(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Could not verify earlier priorities or criteria. The current business comparison is available.")
        return
    prior = {p.candidate.key: p for p in history if p.holding.key == holding and p.candidate.key in pairs}
    if not prior:
        st.caption("No saved research priority for these pairs. Investigate a pair below to record one.")
        return
    rows, details = [], {}
    for key, pair in pairs.items():
        if key not in prior:
            rows.append((key[0], "—", "—", "—", "—", "—", "No saved priority"))
            continue
        earlier = prior[key]
        saved, scores, note = compare(earlier, pair, thresholds, criteria)
        rows.append((key[0], earlier.candidate.end, *scores, note))
        details[key] = earlier, pair, saved
    fields = ("Candidate", "Earlier period", "Earlier test", "New filings only", "New criteria only",
              "Both current", "What changed the result?")
    st.html(view._wrap(view._table("Why the shortlist changed", fields, rows)))
    st.caption("Replay the latest priority for each pair using the last criteria saved before that decision. "
               "Those criteria may differ from what you used. The current test includes unsaved edits above. "
               "One verified miss is decisive. Passing needs all selected measures. Shared exposure and valuation "
               "stay separate.")
    selected = st.selectbox("Inspect a change in the shortlist", list(details), format_func=lambda k: k[0],
                            key=_scope(token, tuple(p.saved_at for p in prior.values())))
    _details(st, *details[selected], criteria, _scope(token, selected, "detail"))
