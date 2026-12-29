"""Compare the pair overlaps removed and introduced by one research alternative."""
from dataclasses import dataclass
from math import fsum

from src import holdings_review as view
from src.holdings_adjusted_moves import points
from src.holdings_business_history import _scope
from src.holdings_candidate_shortfalls import compare_candidates, substitution


@dataclass(frozen=True)
class JointDay:
    partners: tuple
    weight: float
    effect: float


def overlap(window, held, fit, other=None, second=None):
    """Use one prior weight for the substitute. Count each other holding once per date."""
    if other and (not second or other.dates != window.dates or set(other.stocks) != set(window.stocks)):
        return None
    history = {}
    for i, move in enumerate(fit.moves):
        if move.gap >= 0 or other and second.moves[i].gap >= 0:
            continue
        partners = tuple(sorted(k for k, stock in window.stocks.items() if k != held and stock.moves[i].gap < 0
                                and (not other or other.stocks[k].moves[i].gap < 0)))
        if not partners:
            continue
        weight = fsum(window.weights[k][i] for k in (held, *partners))
        effects = [window.weights[k][i] * window.stocks[k].moves[i].gap for k in partners]
        history[i] = JointDay(partners, weight, fsum([window.weights[held][i]*move.gap, *effects]))
    return history


def partner_days(history, name):
    return {i for i, day in history.items() if name in day.partners}


def transition(before, after):
    return len(before - after), len(before & after), len(after - before)


def _row(name, before, after, peers):
    dropped, added = [], []
    for k in peers:
        old = len(partner_days(before, k)) >= 2
        new = len(partner_days(after, k)) >= 2
        if old != new:
            (added if new else dropped).append(k)
    peak = max((d.weight for d in after.values()), default=0)
    effect = min((d.effect for d in after.values()), default=None)
    return (name, *transition(before.keys(), after.keys()), ", ".join(dropped) or "—",
            ", ".join(added) or "—", view.pct(100*peak, signed=False), points(effect))


def _details(st, window, held, name, fit, before, after, peers):
    rows = []
    for peer in peers:
        old, new = partner_days(before, peer), partner_days(after, peer)
        status = ("New recurrence" if len(old) < 2 <= len(new) else "No longer recurring" if len(new) < 2 <= len(old)
                  else "Still recurring" if len(old) >= 2 else "Fewer than two")
        rows.append((peer, len(old), len(new), *transition(old, new), status))
    cols = ("Other holding", f"With {held}", f"With {name}", "Removed", "Same date", "Added", "Review")
    st.html(view._wrap(view._table("Which holdings would overlap instead?", cols, rows)))
    rows = []
    for i in sorted(before.keys() | after.keys()):
        def cells(day):
            return (", ".join(day.partners), view.pct(day.weight*100, signed=False), points(day.effect)) if day else (
                "—", "—", "—")
        actual, gap = substitution(window, fit, held, i)
        rows.append((window.dates[64+i], *cells(before.get(i)), *cells(after.get(i)),
                     points(gap-window.basket[i].gap), points(actual-window.basket[i].actual)))
    if rows:
        fields = ("Close", f"With {held}", "Weight", "Effect", f"With {name}", "Weight", "Effect",
                  "Portfolio gap change", "Portfolio return change")
        st.html(view._wrap(view._table("Joint dates before and after substitution", fields, rows)))
        st.caption("Each group includes the named stock and every other holding falling short alongside it. "
                   "Effect is that group's contribution to the selected fund gap. The final two columns compare "
                   "the entire stock portfolio. A smaller shortfall can coincide with a worse return.")
    else:
        st.caption("Neither company had a joint shortfall with another holding under this test.")


def render(st, windows, fund, held, fits, companies, checks, now, sources, token):
    window = windows[fund]
    peers = sorted(k for k in window.stocks if k != held)
    if not peers or not st.checkbox("Would a candidate remove or create recurring joint shortfalls?",
                                     key=_scope(token, held, "recurrences")):
        return
    symbol = next((k for k in windows if k != fund), None)
    other, dual = None, {}
    if symbol and st.checkbox(f"Require the same two stocks to fall short vs both {fund} and {symbol}",
                              key=_scope(token, held, symbol, "both")):
        other = windows[symbol]
        dual, issues = compare_candidates(other, companies, checks, now)
        for issue in issues:
            st.caption(issue)
        for source in sources:
            if source.startswith(symbol):
                st.caption(source)
    elif not symbol:
        st.caption("The second fund comparison is unavailable. Only the selected fund is tested.")
    before = overlap(window, held, window.stocks[held], other, other.stocks[held] if other else None)
    if before is None:
        st.caption("Both fund fits must cover the same holdings and sessions.")
        return
    rows = [_row(f"Keep {held}", before, before, peers)]
    comparisons = {}
    for name, fit in fits.items():
        after = overlap(window, held, fit, other, dual.get(name))
        if after is not None:
            rows.append(_row(name, before, after, peers))
            comparisons[name] = after
    if not comparisons:
        st.caption("No candidate has the required fits.")
        return
    cols = ("Alternative", "Days removed", "Days retained", "Days added", "Recurrence ended with",
            "New recurrence with", "Peak joint weight", "Worst group effect")
    st.html(view._wrap(view._table(f"Recurring overlaps in place of {held}", cols, rows)))
    st.caption("A recurrence requires two or more joint shortfalls with the same other holding. Counts use "
               "distinct days across all partners. Each day uses the previous close’s full stock weights, "
               "with the candidate in place of the selected holding for that day only. This describes the "
               "last 21 sessions and cannot establish a shared business risk or future diversification.")
    choice = st.selectbox("Trace a change in joint shortfalls", list(comparisons), index=None,
                          key=_scope(token, held, before, comparisons))
    if choice in comparisons:
        _details(st, window, held, choice, fits[choice], before, comparisons[choice], peers)
