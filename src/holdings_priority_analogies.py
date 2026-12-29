"""Reopen comparable research choices at other companies while the next priority is still a draft."""
from collections import defaultdict

from src import holdings_candidate_challenge as challenge, holdings_research_priority as memory, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_candidate_history import matched, series
from src.holdings_priority_history import replay


TITLE = "Earlier research choices with the same starting comparison"


def _pattern(pair, metric, above, focus):
    candidate, holding = pair
    role = "watchlist" if focus == candidate.ticker else "holding" if focus == holding.ticker else "undecided"
    gap = memory.gap(pair, metric)
    order = "tied" if not gap else "ahead" if gap > 0 else "behind"
    return candidate.form, candidate.definition, metric, above, role, order


def examples(history, current, metric, above, focus, profile, watchlist, now):
    pattern = _pattern(current, metric, above, focus)
    grouped = defaultdict(list)
    for item in history:
        if (item.candidate.sec_cik != current[0].sec_cik
                and item.candidate.ticker.replace(".", "-") != current[0].ticker.replace(".", "-")
                and memory.eligible(item.pair, profile, watchlist)):
            grouped[item.pair].append(item)

    cache = {}

    def checked(key):
        if key not in cache:
            try:
                cache[key] = series(key, watchlist[key][2](), now)
            except (OSError, ValueError, RecursionError):
                cache[key] = ()
        return cache[key]

    found, withheld = [], 0
    for pair, decisions in grouped.items():
        # Preserve intervening decisions even when their criteria differ from the new question.
        indexes = [i for i, row in enumerate(decisions[:-1])
                   if _pattern((row.candidate, row.holding), row.metric, row.above, row.focus) == pattern]
        if not indexes:
            continue
        verified = matched(*(checked(key) for key in pair))
        intervals = replay(decisions, None, verified, now)
        for index in indexes:
            item = intervals[index]
            if item.test.issue or item.test.main == "Missing measure" or not item.following.lesson:
                withheld += 1
            else:
                found.append(item)
    return tuple(sorted(found, key=lambda i: i.following.saved_at, reverse=True)), withheld


def render(st, history, current, metric, above, focus, profile, watchlist, now, token):
    if not any(row.lesson and row.candidate.sec_cik != current[0].sec_cik for row in history):
        return
    scope = _scope(token, "other-priorities", metric, above, focus)
    if not st.checkbox("What did I learn from similar watchlist choices?", key=scope):
        return
    items, withheld = examples(history, current, metric, above, focus, profile, watchlist, now)
    receipt = _scope(scope, items, withheld)
    st.caption("Matches use the same filing type, revenue definition, measure, starting order, test direction "
               "and choice of which side to research first. Only decisions about other watchlist companies "
               "against current holdings qualify. Each ends at your next decision for that pair.")
    if withheld:
        st.caption(f"Withheld {withheld} earlier choices without two verified comparable filing pairs, "
                   "a later measure and a follow-up lesson.")
    if not items:
        st.caption("No verified earlier lesson matches this choice.")
        return receipt
    rows = []
    for item in items:
        old = item.test.earlier
        other = f"{old.counter_metric} · {item.test.other}" if hasattr(old, "counter_metric") else "—"
        rows.append((old.candidate.ticker, old.holding.ticker, old.saved_at[:10], item.following.saved_at[:10],
                     item.test.main, other, item.action))
    fields = ("Watchlist", "Holding", "Decision UTC", "Follow-up UTC", metric, "Other case", "Focus")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Newest follow-up first. A revisit condition can be met even when the original reason was wrong. "
               "These comparisons can share holdings and reporting periods.")
    index = st.selectbox("Inspect an earlier lesson", range(len(items)), key=receipt,
                         format_func=lambda i: " vs ".join(rows[i][:2]) + " · " + items[i].following.saved_at)
    item = items[index]
    old, later = item.test.earlier, item.following
    st.text(f"Research first · {old.focus} · {old.why}\n"
            f"Revisit if {old.candidate.ticker} is {'above' if old.above else 'below'} "
            f"{old.holding.ticker} on {metric.lower()}.", width="stretch")
    challenge.recall(st, old, item.test.current)
    st.text(f"Next choice · {later.focus} · {later.why}\nMy lesson · {later.lesson}", width="stretch")
    from src.holdings_research_priority_ui import _table
    ticket = _scope(receipt, index)
    _table(st, [("Then", (old.candidate, old.holding)), ("Follow-up", item.test.current)], ticket,
           title="Reports behind the earlier lesson")
    st.text(f"What is different about {current[0].ticker} that could make this lesson misleading?")
    st.caption("Your draft stays unchanged. No earlier notes or outcomes are copied into this decision.")
    return ticket
