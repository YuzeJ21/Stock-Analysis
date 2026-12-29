"""Follow the annual growth comparison into paired direct quarters available after both 10-Ks."""
from datetime import timedelta
from decimal import Decimal

from src import holdings_review as view
from src.company_sec_online_preview import REVENUE_LABELS, _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_candidate_history import series
from src.holdings_research_priority import gap
from src.holdings_shared_theses import ask_about_results


def subsequent(left, right, business, item):
    """Keep an uninterrupted sequence from both fiscal starts, ending at both latest quarters."""
    if (not left or len(left) != len(right) or business.windows != item.windows
            or business.sales.definition != item.progress.definition):
        return ()
    accepted = max(business.accepted[-1], _utc_timestamp(item.current["accepted_at"]))
    expected = REVENUE_LABELS.get(business.sales.definition[1], "Revenue")
    return aligned_quarters(left, right, *item.windows[-1][1:], expected, accepted)


def aligned_quarters(left, right, base_start, base_end, expected, accepted):
    if not left or len(left) != len(right):
        return ()
    start = _iso_date(base_end) + timedelta(days=1)
    prior = _iso_date(base_start)
    previous = (accepted, accepted)
    pairs = []
    for a, b in zip(reversed(left), reversed(right), strict=True):
        dates = _utc_timestamp(a.accepted), _utc_timestamp(b.accepted)
        if (a.window != b.window or a.form != "10-Q" or a.definition != expected
                or a.start != start.isoformat() or a.prior_start != prior.isoformat()
                or a.prior_end >= base_end or any(t <= t0 for t, t0 in zip(dates, previous, strict=True))
                or gap((a, b), "Revenue growth") is None):
            return ()
        pairs.append((a, b))
        start = _iso_date(a.end) + timedelta(days=1)
        prior = _iso_date(a.prior_end) + timedelta(days=1)
        previous = dates
    return tuple(pairs)


def _lead(value):
    if value is None:
        return "Unknown"
    return "Candidate" if value > 0 else "Holding" if value < 0 else "Tied"


def _status(original, changes):
    if not changes:
        return "No matched follow-up"
    if original <= 0:
        return "New lead" if changes[-1] > 0 else "No current lead"
    if all(x > 0 for x in changes):
        return "Led every quarter"
    if changes[-1] > 0:
        return "Lead returned"
    return "Tied now" if changes[-1] == 0 else "Lead reversed"


def _detail(st, pairs, token):
    rows, observations, labels = [], {}, {}
    for code, pair in zip("ABC", pairs):
        a, b = pair
        sales = gap(pair, "Revenue growth")
        margin = gap(pair, "Operating margin change")
        rows.append((a.end, view.pct(Decimal(a.values[0])), view.pct(Decimal(b.values[0])),
                     view.pct(sales, unit=" pp"), view.pct(margin, unit=" pp"), _lead(sales)))
        date = max(_utc_timestamp(row.accepted) for row in pair).date()
        line = (f"For {a.start} to {a.end}, year-over-year sales growth was {a.values[0]}% for the candidate "
                f"and {b.values[0]}% for the holding.")
        if margin is not None:
            line += (f" Operating margin changed by {a.values[1]} and {b.values[1]} percentage points respectively "
                     "from a year earlier.")
        observations[code] = date, line, ""
        labels[code] = f"the quarter ended {a.end}"
    a, b = pairs[-1]
    st.text(f"Candidate {a.ticker} · Holding {b.ticker}", width="stretch")
    fields = ("Quarter end", "Candidate growth", "Holding growth", "Growth gap", "Margin change gap", "Growth lead")
    st.html(view._wrap(view._table("How the business comparison changed", fields, rows)))
    with st.expander("Trace the quarterly comparisons"):
        for pair in pairs:
            for row in pair:
                st.caption(f"{row.ticker} · {row.definition} · Current quarter accepted {row.accepted}")
                for start, end, url in ((row.start, row.end, row.source), (row.prior_start, row.prior_end, row.prior_source)):
                    st.link_button(f"{row.ticker} · {start} to {end}", url, key=_scope(token, row.key, end))
    if st.checkbox("Test two explanations for this growth comparison", key=token+"-question"):
        for code, (day, text, _) in observations.items():
            st.text(f"{code} · Both filings available {day} UTC · {text}", width="stretch")
        st.caption("Only the two explanations you enter and the dated comparisons above go to this Mac’s "
                   "on-device model when requested. It may choose one observation and a question, or abstain.")
        ask_about_results(st, token, observations, labels, "Why the growth gap changed",
                          "Ask this Mac which quarter to question", "hp-candidate-quarter-question")


def render(st, records, valid, results, candidates, outcomes, now, token):
    histories = {key: series(key, records[key], now) for key in {k for pair in valid for k in pair}}
    rows, available = [], {}
    for a, b in valid:
        pairs = subsequent(histories[a], histories[b], candidates[a], outcomes[b])
        annual = results[a, b].candidate_gap - results[a, b].holding_gap
        gaps = [gap(pair, "Revenue growth") for pair in pairs]
        margin = gap(pairs[-1], "Operating margin change") if pairs else None
        rows.append((a[0], b[0], view.pct(annual, unit=" pp"), len(pairs), pairs[-1][0].end if pairs else "—",
                     view.pct(gaps[-1] if gaps else None, unit=" pp"), view.pct(margin, unit=" pp"), _status(annual, gaps)))
        if pairs:
            available[a, b] = pairs
    fields = ("Candidate", "Holding", "Annual growth gap", "Quarters", "Latest end", "Latest growth gap",
              "Latest margin change gap", "Growth lead")
    st.html(view._wrap(view._table("What happened after the annual comparison?", fields, rows)))
    st.caption("Gaps are candidate minus holding. Compare each direct quarter with its own year-ago quarter "
               "using growth and margin changes at displayed precision. The annual hurdle stays annual. "
               "Both latest reports must line up, with no gaps from fiscal start and no reports accepted before "
               "or at the later 10-K. This retrospective check cannot establish a future advantage.")
    if available:
        key = st.selectbox("Trace a growth comparison after the 10-K", list(available),
                           format_func=lambda pair: f"{pair[0][0]} vs {pair[1][0]}", key=token+"-quarters")
        _detail(st, available[key], _scope(token, key, available[key]))
