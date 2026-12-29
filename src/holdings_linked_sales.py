"""Overlap between a linked valuation stress and direct reports published after both saves."""
from dataclasses import dataclass
from datetime import datetime

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_repeat_evidence import Check, totals
from src.holdings_scenarios import scenario_weight

TITLE = "Shared valuation exposure and new quarterly evidence"
COLUMNS = ("Repeat nearer", "Saved nearer", "Tied", "No crossing", "Unknown")


@dataclass(frozen=True)
class Signal:
    cutoff: datetime
    check: Check | None
    reason: str

    def status(self, boundary):
        if not boundary or boundary.start <= 0:
            return "Unknown"
        if not boundary.flagged:
            return "No crossing"
        if not self.check:
            return "Unknown"
        return {"Repeat": "Repeat nearer", "Saved": "Saved nearer", "Tied": "Tied"}.get(
            self.check.closer, "Unknown")


def memberships(groups):
    """A repeated holding must clear the latest applicable link date in the combined view."""
    sets, combined = {}, {}
    for i, group in enumerate(groups, 1):
        stamp = _utc_timestamp(group.saved_at)
        members = sets[f"#{i}"] = {}
        for link in group.links:
            members[link.identity] = stamp
            combined[link.identity] = max(stamp, combined.get(link.identity, stamp))
    if len(sets) > 1:
        sets["All selected once"] = combined
    return sets


def _period(q, pair):
    return q.period.start, q.period.end, pair.prior.period.start, pair.prior.period.end


def _quarters(match):
    case, pace = match
    return zip(case.year.reports, pace.pairs, strict=True)


def signal(key, stamp, window, matches, results):
    if key not in matches or key[0] not in results:
        return Signal(stamp, None, "No matched model and reports")
    case, _ = matches[key]
    cutoff = max(stamp, _utc_timestamp(case.saved))
    found = [(q, p) for q, p in _quarters(matches[key]) if _period(q, p) == window
             and q.identity == p.prior.identity == key]
    if len(found) != 1:
        return Signal(cutoff, None, "No exact quarter pair")
    q, p = found[0]
    if q.accepted_at <= cutoff:
        return Signal(cutoff, None, "Already public at save")
    row = totals(case, ((q, p),), results[key[0]].revised)
    return Signal(cutoff, row, row.closer if row else "No positive prior base")


def _summary(st, signals, operating, equity, values):
    rows = []
    for label, group in signals.items():
        for name, boundaries in (("EV", operating), ("Common equity", equity)):
            buckets = {k: [] for k in COLUMNS}
            for key, item in group.items():
                buckets[item.status(boundaries.get(key[0]))].append(key[0])
            rows.append((label, name, *(scenario_weight(stock_exposure(values, members)[1])
                                        for members in buckets.values())))
    st.html(view._wrap(view._table(TITLE, ("Link", "Model basis", *COLUMNS), rows)))


def render(st, groups, matches, results, operating, equity, values, day, limit, token):
    sets = memberships(groups)
    combined = next(reversed(sets.values()))
    windows = sorted({_period(q, p) for key in combined if key in matches
                      for q, p in _quarters(matches[key])}, reverse=True)
    if not windows:
        st.caption("The linked companies need at least one direct quarter and its year-ago report.")
        return
    window = st.selectbox("Compare the same reporting period", windows, key=token+"-period",
                          format_func=lambda w: f"{w[0]} to {w[1]} · prior {w[2]} to {w[3]}")
    signals = {label: {key: signal(key, stamp, window, matches, results) for key, stamp in members.items()}
               for label, members in sets.items()}
    _summary(st, signals, operating, equity, values)
    st.caption(f"Weights use all confirmed stocks at the {day} close. The first three results require a modeled "
               f"decline of at least {limit:g}% if the error lasts. No crossing uses the model alone. Unknown "
               "includes missing valuations and crossings without eligible sales. The combined row tests each "
               "holding once, after its latest selected link and model save.")
    label = (st.selectbox("Trace a linked exposure", tuple(sets), index=len(sets)-1, key=token+"-group")
             if len(sets) > 1 else next(iter(sets)))
    rows, sources = [], []
    for key, item in sorted(signals[label].items()):
        name = key[0]
        row = item.check
        amounts = ("—",)*3
        if row:
            q, pair = row.pairs[0]
            amounts = tuple(view.money(x) for x in (row.actual, row.original, row.replay))
            sources.append((name, pair.prior, q))
        rows.append((name, item.cutoff.date() if key in matches else "—", *amounts, item.reason,
                     item.status(operating.get(name)), item.status(equity.get(name))))
    fields = ("Holding", "Later save UTC", "Reported", "Saved path", "Repeat path", "Closer", "EV", "Common equity")
    st.html(view._wrap(view._table("Quarterly sales behind the exposure", fields, rows)))
    st.caption("Only direct 10-Qs accepted strictly after both saves count, even if the quarter ended earlier. "
               "Each target uses that company’s prior-year quarterly sales share. Closeness compares absolute "
               "gaps before rounding. One quarter cannot establish a shared cause, a full-year miss or a price move.")
    if sources:
        with st.expander("Verify sales and timing for these holdings"):
            for name, prior, q in sources:
                cutoff = signals[label][q.identity].cutoff
                st.caption(f"{name} · Later save {cutoff.isoformat()} · Accepted {q.accepted_at.isoformat()} · "
                           f"Year-ago sales {view.exact_usd(prior.figures[q.period.facts['revenue'].definition[1]])}")
                with st.container(horizontal=True):
                    for report in (prior, q):
                        st.link_button(f"{name} · 10-Q · {report.period.end}", report.period.source_url,
                                       key=_scope(token, label, name, report.period.end))
    if len(windows) > 1:
        from src.holdings_linked_sales_trend import render as trend
        trend(st, groups, label, sets[label], signals[label], window, matches, results, operating, equity, values,
              _scope(token, label, window, operating, equity))
