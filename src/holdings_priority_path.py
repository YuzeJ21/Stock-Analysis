"""Trace conditions that changed between two research decisions, including temporary reversals."""
from src import holdings_research_priority as memory, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_priority_interim import _observation
from src.holdings_shared_theses import ask_about_results

TITLE = "What changed between these reviews?"


def intervening(item, verified):
    """The checked history retains at most three consecutive matched pairs, newest first."""
    if item.test.issue or item.status != "Later pair" or len(verified) != 3:
        return
    prior = item.test.earlier
    last, middle, first = verified
    if (first != (prior.candidate, prior.holding) or last != item.test.current
            or memory.comparison_issue(prior, middle)
            or middle[0].end >= last[0].start
            or max(_utc_timestamp(p.accepted) for p in middle) >= min(_utc_timestamp(p.accepted) for p in last)):
        return
    return middle


def trajectory(values, above):
    if None in values:
        return "Incomplete"
    first, middle, final = (bool(x) and (x > 0) == above for x in values)
    if first == final:
        if first == middle:
            return "Met throughout" if first else "Never met"
        return "Lapsed then returned" if first else "Appeared then cleared"
    if final:
        return "Met since middle report" if middle else "Met only at end"
    return "Lapsed only at end" if middle else "Unmet since middle report"


def render_path(st, item, verified, scope):
    middle = intervening(item, verified)
    if not middle:
        return
    old = item.test.earlier
    tests = [("Revisit", old.metric, old.above)]
    if hasattr(old, "counter_metric"):
        tests.append(("Other case", old.counter_metric, old.focus == old.holding.ticker))
    path = tuple(reversed(verified))
    rows = []
    for name, metric, above in tests:
        gaps = [memory.gap(pair, metric) for pair in path]
        rows.append((name, metric, "Above" if above else "Below",
                     *(view.pct(g, unit=" pp") if g is not None else "Unknown" for g in gaps),
                     trajectory(gaps, above)))
    fields = ("Test", "Measure", f"{old.candidate.ticker} vs {old.holding.ticker}",
              *(pair[0].end for pair in path), "Condition over time")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    day = max(_utc_timestamp(p.accepted) for p in middle).date()
    st.caption(f"Both middle reports were available by {day} UTC. Gaps show candidate minus holding. "
               "A tie meets neither direction. These three observations cannot tell us when you read the filings "
               "or why you chose a focus. The saved result still compares the two endpoints.")
    if len(tests) > 1 and st.checkbox("Question both explanations across these reports", key=scope+"-review"):
        metrics = [metric for _, metric, _ in tests]
        observations, labels = {}, {}
        for code, pair in zip("ABC", path, strict=True):
            if observation := _observation(pair, metrics):
                observations[code] = observation
                labels[code] = f"the reports ending {pair[0].end}"
                st.text(f"{code} · Available {observation[0]} UTC · {observation[1]}", width="stretch")
        st.caption("Only the dated observations above and the two explanations below go to this Mac’s model "
                   "when requested. It can select one question or abstain.")
        ask_about_results(st, scope, observations, labels, "Earlier reason for prioritizing this company",
                          "Ask this Mac about the change in direction", "hp-priority-path-question",
                          drafts=(old.why, old.alternative))
    return middle
