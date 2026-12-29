"""Trace fund-adjusted shortfalls to reviewed groups and test dependence on a single stock."""
from dataclasses import dataclass
from math import fsum

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_adjusted_moves import points
from src.holdings_business_history import _scope
from src.holdings_drivers import reviewed_business_groups
from src.holdings_sessions import close_time


@dataclass(frozen=True)
class GapDay:
    index: int
    day: str
    timing: str
    linked: float
    other: float
    portfolio: float
    leader: str
    rest: float
    breadth: int

    @property
    def both(self):
        return self.linked < 0 and self.portfolio < 0

    @property
    def persists(self):
        return self.both and self.rest < 0 and self.rest + self.other < -1e-10


def _sum(parts):
    value = fsum(parts)
    return 0. if abs(value) < 1e-10 else value


def trace(window, groups):
    """The combined window begins only once every selected description has been recorded."""
    names = sorted({link.ticker for group in groups for link in group.links})
    saved = max(_utc_timestamp(group.saved_at) for group in groups)
    history = []
    for i, day in enumerate(window.dates[64:]):
        start = close_time(_iso_date(window.dates[63+i]))
        end = close_time(_iso_date(day))
        timing = "After" if saved < start else "Before" if saved >= end else "Spans save"
        parts = {k: window.weights[k][i] * fit.moves[i].gap for k, fit in window.stocks.items()}
        leader = min(names, key=parts.__getitem__)
        linked = _sum(parts[k] for k in names)
        rest = _sum(parts[k] for k in names if k != leader)
        other = _sum(v for k, v in parts.items() if k not in names)
        history.append(GapDay(i, day, timing, linked, other, window.basket[i].gap, leader, rest,
                              sum(parts[k] < 0 for k in names)))
    return tuple(history)


def _summary(label, timing, days):
    eligible = [d for d in days if d.timing == timing]
    shared = [d for d in eligible if d.both]
    worst = min(shared, key=lambda d: d.linked, default=None)
    return (label, timing, len(eligible), sum(d.portfolio < 0 for d in eligible), len(shared),
            sum(d.persists for d in shared), worst.day if worst else "—", points(worst.linked) if worst else "—")


def _inspect(st, window, days, groups, token):
    shared = sorted((d for d in days if d.both), key=lambda d: (d.timing != "After", d.linked))
    if not shared:
        st.caption("No day had both a negative linked contribution and a portfolio shortfall.")
        return
    rows = [(d.day, d.timing, d.breadth, points(d.linked), points(d.other), points(d.portfolio),
             d.leader, points(d.rest), points(d.rest + d.other), "Yes" if d.persists else "No") for d in shared]
    fields = ("Date", "Timing", "Names below fit", "Linked", "Outside", "Portfolio gap", "Largest drag",
              "Linked without it", "Portfolio without it", "Both still short")
    st.html(view._wrap(view._table("Shared shortfalls without the largest drag", fields, rows)))
    st.caption("For each day set aside the most negative linked contribution, keeping the full portfolio "
               "denominator. No stock weight is redistributed. An exact tie uses the first ticker alphabetically.")
    selected = st.selectbox("Inspect individual contributions", [d.day for d in shared], key=token+"-day")
    day = next((d for d in shared if d.day == selected), None)
    if not day:
        return
    rows = []
    for name, stock in window.stocks.items():
        numbers = [str(n) for n, group in groups if any(link.ticker == name for link in group.links)]
        weight = window.weights[name][day.index]
        move = stock.moves[day.index]
        rows.append((name, " + ".join(numbers) or "Outside", view.pct(weight*100, signed=False),
                     view.pct(move.actual), view.pct(move.fitted), points(move.gap), points(move.gap * weight)))
    fields = ("Stock", "Links", "Prior weight", "Actual", "Fitted", "Gap", "Contribution")
    st.html(view._wrap(view._table(f"Contributions to linked gaps on {day.day}", fields, rows)))


def render(st, profile, root, summaries, now, fund, window, *, price_inputs=None):
    keys = tuple(p.identity for p in profile.positions)
    if set(window.stocks) != {k[0] for k in keys}:
        st.caption("The position sheet changed. Reopen the price comparison.")
        return
    focus = st.session_state.get("hp-paired-check")
    exact = None
    if focus:
        from src.holdings_daily_followup import resolve
        exact = resolve(focus, profile, root, summaries, now, price_inputs)
        if not exact:
            st.session_state.pop("hp-paired-check", None)
            st.warning("The saved link or the five-session evidence changed. Reopen Daily research.")
            return
        st.button("Return to all shared links", key="hp-all-gap-links", on_click=st.session_state.pop,
                  args=("hp-paired-check", None))
    groups = reviewed_business_groups(
        st, root, profile, summaries, keys, now, prefix="hp-gap-business",
        inputs=(fund, window, focus), exact=exact,
        explanation="Compare selected links with the same 21 sessions and fitted returns. The business question "
                    "can have different effects on each company. Joint shortfalls cannot establish a cause.")
    if groups is None:
        return
    if not groups:
        st.caption("Choose a shared assumption whose saved links match current disclosures in Financials.")
        return
    numbered = list(enumerate(groups, 1))
    if price_inputs:
        from src.holdings_gap_followup import render as follow
        follow(st, profile, groups, fund, window, now, *price_inputs, root=root, focus=focus)
    selections = {}
    for n, group in numbered:
        names = ", ".join(link.ticker for link in group.links)
        selections[f"#{n} · {names}"] = [(n, group)]
        st.text(f"#{n} · Saved {group.saved_at} · {group.event}", width="stretch")
    if len(groups) > 1:
        selections["Combined once per holding"] = numbered
    traces = {label: trace(window, [g for _, g in selection]) for label, selection in selections.items()}
    rows = [_summary(label, period, days) for label, days in traces.items() for period in ("After", "Before")]
    cols = ("Linked holdings", "vs save", "Sessions", "Portfolio below fit", "Both short",
            "Both without largest drag", "Worst shared date", "Linked effect")
    st.html(view._wrap(view._table(f"Business links and shortfalls vs {fund}", cols, rows)))
    st.caption("Both short means the portfolio trailed its fit and the linked stocks contributed a negative "
               "gap in total. The worst date uses the linked contribution. The combined row counts overlapping "
               "stocks once and uses the latest selected save. Current quantities apply throughout.")
    st.caption("After requires the description to predate the prior close. Before includes sessions ending "
               "by the save time. Sessions spanning the save are excluded from both counts and labelled separately below.")
    token = _scope(profile.revision, fund, groups, window)
    selected = st.selectbox("Inspect a business link", list(traces), key=token+"-group")
    if selected in traces:
        _inspect(st, window, traces[selected], selections[selected], _scope(token, selected))
