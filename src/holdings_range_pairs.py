"""Look for simultaneous forecast errors, including companies never linked in a saved test."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_shared_confidence import bounds


@dataclass(frozen=True)
class Case:
    first: tuple
    second: tuple

    @property
    def period(self):
        return self.first[0].start, self.first[0].end

    @property
    def sides(self):
        if not all(q for _, q in (self.first, self.second)):
            return
        sides = []
        for entry, quarter in (self.first, self.second):
            d = entry.range_distance(quarter.figures[entry.basis])
            sides.append("Above" if d > 0 else "Below" if d < 0 else "Inside")
        return tuple(sides)

    @property
    def result(self):
        sides = self.sides
        if not sides:
            return "Unknown"
        if sides.count("Inside"):
            return "Both inside" if sides.count("Inside") == 2 else "One miss"
        return "Both " + sides[0].lower() if sides[0] == sides[1] else "Opposite misses"

    @property
    def quiet(self):
        return self.result in ("Both below", "Both above", "Opposite misses") and all(
            e.test_result(q.figures[e.basis]) is False for e, q in (self.first, self.second))

    @property
    def expected(self):
        chances = [e.range_confidence for e, _ in (self.first, self.second)]
        if self.sides and all(chances):
            return bounds([int(p) for p in chances])[-1][1:]


def paired(periods, current):
    windows = defaultdict(dict)
    for (ticker, cik, basis, timing), rows in periods.items():
        key = ticker, cik
        for entry, quarter in rows:
            if not entry.low_usd:
                continue
            if (not quarter or not current(key) or not quarter.matches(entry) or basis in quarter.conflicts
                    or quarter.accepted_at <= _utc_timestamp(entry.saved_at)):
                quarter = None
            windows[basis, timing, entry.start, entry.end][key] = entry, quarter
    groups = defaultdict(list)
    for (basis, timing, _, _), companies in windows.items():
        for a, b in combinations(sorted(companies), 2):
            if a[1] == b[1]:
                continue
            case = Case(companies[a], companies[b])
            groups[a, b, basis, timing].append(case)
    return groups


def distinct(cases):
    """Choose by fiscal dates alone. An unavailable report must not change which periods count."""
    accepted = []
    for case in sorted(cases, key=lambda c: (c.period[1], c.period[0])):
        if not accepted or accepted[-1].period[1] < case.period[0]:
            accepted.append(case)
    return accepted


def _summary(cases):
    counts = Counter(c.result for c in cases)
    total = len(cases)
    return (f"{total-counts['Unknown']} of {total}", *(counts[k] for k in
            ("Both below", "Both above", "Opposite misses", "One miss", "Both inside")), sum(c.quiet for c in cases))


def _confidence(st, cases):
    known = [c for c in cases if c.expected]
    if not known:
        return
    actual = sum("Inside" not in c.sides for c in known)
    # Two-company probability bounds have integer percent endpoints.
    low, high = (Decimal(sum(int(c.expected[i]) for c in known))/100 for i in (0, 1))
    st.text(f"Both confidence estimates available · {len(known)} scored periods\n"
            f"Expected number with two misses · {low:.2f} to {high:.2f} · Observed · {actual}", width="stretch")
    st.caption("The interval adds the lower and upper chances of two misses in each period. It describes the "
               "expected count implied by your estimates. Any observed count can differ from that expectation.")


def render(st, periods, labels, current, selection):
    if len({key[:2] for key, group in periods.items() if any(e.low_usd for e, _ in group)}) < 2:
        return
    if not st.checkbox("Which companies did I misjudge together?", key=selection+"-pairs"):
        return
    groups = paired(periods, current)
    if not groups:
        st.caption("Need two ranges on the same US GAAP measure and fiscal dates, both locked before the "
                   "quarter or both during it.")
        return

    def name(key):
        a, b, basis, timing = key
        return f"{a[0]} and {b[0]} · {labels[basis]} · {timing}"

    history = {k: distinct(v) for k, v in sorted(groups.items())}
    fields = ("Pair · Measure · Timing", "Verified", "Both below", "Both above", "Opposite misses",
              "One miss", "Both inside", "Both missed with quiet rules")
    rows = [(name(key), *_summary(cases)) for key, cases in history.items()]
    st.html(view._wrap(view._table("Forecast errors in the same reporting period", fields, rows)))
    st.caption("Only current holdings with identical fiscal dates, measure and lock timing enter each pair. "
               "Within a pair the earliest ending nonoverlapping periods count once, even across multiple saved "
               "questions. Pairs can share results. Do not add their counts or infer a common cause. "
               "A quiet pair requires two existing dollar rules that stayed off.")
    key = st.selectbox("Trace simultaneous misses or counterexamples", list(history), format_func=name,
                       key=_scope(selection, tuple(history)))
    cases = history[key]
    if skipped := len(groups[key])-len(cases):
        st.caption(f"Overlapping periods excluded · {skipped}")
    _confidence(st, cases)
    rows = []
    for c in reversed(cases):
        sides = c.sides or ("—", "—")
        rows.append((*c.period, *sides, c.result, "Yes" if c.quiet else "—"))
    fields = ("Start", "End", key[0][0], key[1][0], "Result", "Both missed quietly")
    st.html(view._wrap(view._table("Paired forecast record", fields, rows)))
    chosen = st.selectbox("Check a matched quarter", list(reversed(cases)), format_func=lambda c: c.period[1],
                          key=_scope(selection, key, cases))
    for entry, quarter in (chosen.first, chosen.second):
        st.text(f"{entry.ticker} · {entry.basis} · Locked {entry.saved_at}\n{entry.range_label}\n"
                f"{entry.test_label() or 'No dollar rule'}", width="stretch")
        if quarter:
            amount = quarter.figures[entry.basis]
            rule = {True: "Fired", False: "Quiet", None: "No rule"}[entry.test_result(amount)]
            st.text(f"Reported {view.exact_usd(amount)} · {entry.range_result(amount)} · {rule}", width="stretch")
            st.link_button(f"{entry.ticker} · 10-Q accepted {quarter.accepted_at.date()}", quarter.period.source_url,
                           key=_scope(selection, entry, "filing"))
        else:
            st.caption("Unscored. Check the original 10-Q, dates, definitions and freshness.")
        st.button(f"Open {entry.ticker} expectation · {entry.end}", key=_scope(selection, entry, "open"),
                  on_click=st.session_state.__setitem__, args=(selection, f"{entry.ticker} · {entry.end}"))
