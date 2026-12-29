"""Look for missing business questions behind recurring pairs of fund-adjusted gaps."""
from dataclasses import dataclass

from src import holdings_hypothesis_store as store, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_adjusted_moves import adjusted_windows, compare_pairs, points
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_drivers import _QUESTIONS, _displayed_evidence, _excerpt_rows, _show_excerpts, note_rows
from src.holdings_hypothesis_ui import _current_groups
from src.holdings_sessions import close_time


@dataclass(frozen=True)
class Finding:
    keys: tuple
    days: tuple
    common: tuple | None
    worst: int
    next_worst: int
    status: str
    current: tuple
    after: tuple
    questions: tuple


def find_pairs(profile, windows, fund, summaries, history, now):
    """Require two shortfalls on the selected fund. A missing second fit is unknown."""
    keys = {p.ticker: p.identity for p in profile.positions}
    window = windows.get(fund)
    if (not profile.confirmed or profile.unmatched or not window or set(window.stocks) != set(keys)
            or len(keys) != len(profile.positions)):
        return {}
    other = next((v for k, v in windows.items() if k != fund and v.dates == window.dates
                  and set(v.stocks) == set(keys)), None)
    second = compare_pairs(other) if other else None
    evidence = {q: _displayed_evidence(q, keys.values(), summaries) for q in _QUESTIONS}
    groups = [(row, row == match) for row, _, match in _current_groups(history, lambda q: evidence.get(q, {}))
              if _utc_timestamp(row.saved_at) <= now]
    findings = {}
    for name, pair in compare_pairs(window).items():
        if len(pair.below) < 2:
            continue
        ids = tuple(keys[k] for k in pair.names)
        shared = [(row, matches) for row, matches in groups if set(ids) <= set(row.group[2])]
        current = tuple(row for row, matches in shared if matches)
        status = "Current" if current else "Recheck evidence" if shared else "No saved link"
        first = min((_utc_timestamp(r.saved_at) for r in current), default=None)
        after = tuple(i for i in pair.below if first and first < close_time(_iso_date(window.dates[63+i])))
        common = tuple(i for i in pair.below if i in second[name].below) if second else None
        i, j = sorted(pair.below, key=pair.contributions.__getitem__)[:2]
        questions = tuple(q for q, matches in evidence.items() if set(ids) <= matches.keys())
        findings[name] = Finding(ids, pair.below, common, i, j, status, current, after, questions)
    return findings


def _receipt(profile, checks, benchmarks, windows, summaries, revision, fund, finding, question):
    prices = tuple(checks.get(p.identity, {}).get("closes") for p in profile.positions)
    notes = _displayed_evidence(question, (p.identity for p in profile.positions), summaries)
    return _scope("gap-question", profile.revision, prices, benchmarks, windows, notes, revision,
                  fund, finding, question)


def reopen(st, request, profile, root, summaries, checks, benchmarks, now):
    """Rebuild from fresh local evidence. Carry no roles, tests, consent or scenario values."""
    fund, name, question, receipt = request
    if profile.confirmed and not profile.unmatched:
        try:
            result = analyze_holdings(profile.positions, checks, today=now.date(), benchmarks=benchmarks,
                                      positions_as_of=profile.as_of)
            windows, _ = adjusted_windows(result, checks, benchmarks, now=now)
            history, revision = store.load_hypotheses(root)
            found = find_pairs(profile, windows, fund, summaries, history, now).get(name)
            if (found and question in found.questions and
                    receipt == _receipt(profile, checks, benchmarks, windows, summaries, revision,
                                        fund, found, question)):
                st.session_state.update({"hp-drivers": True, "hp-driver-question": question, "hp-driver-shared": True})
                st.caption(f"From Stress test · {name} fell short together on {len(found.days)} sessions vs {fund}. "
                           "Review the disclosures and decide which companies, if any, belong in a shared test.")
                return
        except (OSError, ValueError, RecursionError):
            pass
    st.session_state["hp-drivers"] = False
    st.warning("Prices, holdings or business evidence changed. Reopen this pair in Stress test.")


def render(st, profile, root, summaries, checks, benchmarks, now, fund, windows, inventories, coverage, watchlist,
           *, focus=None):
    try:
        history, revision = store.load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify saved links. No pair can be classified as unreviewed.")
        return
    found = find_pairs(profile, windows, fund, summaries, history, now)
    token = _scope(profile.revision, fund, windows, revision, found)
    if focus is not None:
        from src.holdings_daily_gaps import select
        select(st, focus, profile, windows, summaries, found, token, fund)
    if not found:
        st.caption(f"No pair fell below its {fund} fits together on two or more of these sessions.")
        return
    window = windows[fund]
    pairs = compare_pairs(window)
    alternate = next((k for k in windows if k != fund), None)
    order = sorted(found, key=lambda k: (bool(found[k].current), -len(found[k].common or ()),
                                         pairs[k].contributions[found[k].next_worst], k))
    rows = []
    for label in order:
        t, values = found[label], pairs[label].contributions
        rows.append((label, t.status, len(t.days), len(t.common) if t.common is not None else "—",
                     len(t.after) if t.current else "—", window.dates[64+t.worst], points(values[t.worst]),
                     window.dates[64+t.next_worst], points(values[t.next_worst])))
    fields = ("Pair", "Shared test", f"Both below {fund} fit", "Both funds", "After save",
              "Worst date", "Contribution", "Next worst", "Contribution")
    st.html(view._wrap(view._table("Recurring shortfalls and research gaps", fields, rows)))
    st.caption("Pairs without a current shared test appear first. Both funds counts the same dates under SPY "
               "and QQQ. A dash means a missing fit or no current link. After save requires a current link "
               "in one saved group before the previous close. The next worst date excludes the largest joint "
               "drag. Contributions use prior portfolio weights. Do not add overlapping pairs.")
    label = st.selectbox("Investigate a recurring pair", order, index=None, key=token+"-pair")
    if label not in found:
        return
    t, pair = found[label], pairs[label]
    rows = []
    for i in sorted(t.days, key=pair.contributions.__getitem__):
        rows.append((window.dates[64+i], *(points(window.stocks[k].moves[i].gap) for k in pair.names),
                     points(pair.contributions[i]), points(window.basket[i].gap),
                     "—" if t.common is None else "Yes" if i in t.common else "No",
                     "—" if not t.current else "Yes" if i in t.after else "No"))
    fields = ("Date", *(f"{k} gap" for k in pair.names), "Pair effect", "Portfolio gap",
              f"Also vs {alternate}" if alternate else "Other fit", "After save")
    st.html(view._wrap(view._table(f"Joint gaps for {label} vs {fund}", fields, rows)))
    from src.holdings_gap_filings import render as render_filings
    render_filings(st, profile, window, t, pair, inventories, checks, coverage, now, _scope(token, label))
    if t.current:
        from src.holdings_gap_challenge import render as challenge
        challenge(st, t, window, pair, watchlist, _scope(token, label, "challenge"))
    if not t.questions:
        st.caption("No shared operating topic in the available notes. Check the disclosures in Financials.")
        return
    st.caption("Both companies mention a topic in the same question. A common cause is unproven. "
               "Notes may be guidance or may postdate the price moves.")
    q = st.selectbox("Check a possible business question", t.questions, index=None, key=_scope(token, label))
    if q not in t.questions:
        return
    prompt, left, right = _QUESTIONS[q]
    st.markdown(f"**{prompt}**")
    _show_excerpts(st, [row for key in t.keys for row in _excerpt_rows(
        key[0], summaries[key], note_rows(summaries[key], focus=left + right))])
    receipt = _receipt(profile, checks, benchmarks, windows, summaries, revision, fund, t, q)
    st.button("Review this question in Financials", key=receipt, on_click=st.session_state.update,
              args=({"hp-section": "Financials", "hp-gap-question": (fund, label, q, receipt)},))
