"""Check which results favor the first forecast, half the revision or the new forecast."""
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_first_estimates import RevisionReplay, _read, _same
from src.holdings_staggered_results import segments


def verdict(first, lock, actual):
    replay = RevisionReplay(Decimal(first.usd), Decimal(lock.usd), actual)
    a, _, b = replay.errors
    change = "Farther" if a < b else "Closer" if a > b else "Tied"
    closest = " / ".join(label for label, error in zip(("First", "Half", "Revised"), replay.errors, strict=True)
                         if error == min(replay.errors))
    rule = {True: "Flagged", False: "Quiet", None: "No rule"}[lock.test_result(actual)]
    return change, closest, rule


def bands(first, lock):
    if (not _same(first, lock) or _utc_timestamp(first.saved_at) >= _utc_timestamp(lock.saved_at)
            or not lock.low_usd or Decimal(first.usd) == Decimal(lock.usd)):
        return ()
    with localcontext() as precision:
        precision.prec = 64
        a, b = Decimal(first.usd), Decimal(lock.usd)
        low, high = Decimal(lock.low_usd), Decimal(lock.high_usd)
        # All pairwise ties between the first point, halfway point and new point.
        edges = [low, high, (a+b)/2, (3*a+b)/4, (a+3*b)/4]
        if lock.review_when:
            edges.append(Decimal(lock.review_usd))

        def classify(actual):
            return verdict(first, lock, actual) if low <= actual <= high else None

        return tuple(span for span in segments(edges, False, classify) if span.fit)


def _show(st, first, lock, parts, reported=None):
    a, b = Decimal(first.usd), Decimal(lock.usd)
    st.text(f"First estimate · {view.exact_usd(a)} · Saved {first.saved_at}\n"
            f"Halfway · {view.exact_usd((a+b)/2)} · Revised · {view.exact_usd(b)}\n"
            f"{lock.range_label} · {lock.test_label() or 'No dollar rule'}", width="stretch")
    fields = ("Possible result (USD)", "Revised vs first", "Closest", "Dollar rule")
    rows = [(s.label(), *s.fit) for s in parts]
    if reported is not None:
        fields += ("Reported",)
        rows = [(*row, "Yes" if part.touches(reported, reported) else "—")
                for row, part in zip(rows, parts, strict=True)]
    st.html(view._wrap(view._table("Revision outcomes within my range", fields, rows)))
    st.caption("First is your separately saved estimate. Half applies half of the change. Closer means smaller "
               "absolute error. Brackets include endpoints, parentheses exclude them. No probabilities are assumed.")
    if any(p.fit[0] == "Farther" and p.fit[2] == "Quiet" for p in parts):
        # The first estimate's advantage is largest at the quiet edge toward the first point.
        edge = Decimal(lock.low_usd if a < b else lock.high_usd)
        if (a < b and lock.review_when == "Below") or (a > b and lock.review_when == "Above"):
            edge = max(edge, Decimal(lock.review_usd)) if a < b else min(edge, Decimal(lock.review_usd))
        extra = abs(edge-b)-abs(edge-a)
        st.text(f"Largest extra error with a quiet rule · {view.exact_usd(extra)} at a result of "
                f"{view.exact_usd(edge)}. What evidence supports the full change?", width="stretch")


def preview(st, profile, firsts, draft):
    first = next((f for f in firsts if _same(f, draft)), None)
    if not first or not (parts := bands(first, draft)):
        return ()
    _show(st, first, draft, parts)
    return profile.revision, _scope(first)


def still_matches(fd, profile, lock, now, receipt):
    if not profile.confirmed or profile.unmatched or profile.revision != receipt[0]:
        return False
    firsts, _ = _read(fd, now)
    return any(_same(f, lock) and _scope(f) == receipt[1] and bands(f, lock) for f in firsts)


def history(st, cases, labels):
    pairs = [(first, lock, report, match, parts) for first, lock, report, _, match, _ in cases
             if match and (parts := bands(first, lock))]
    if not pairs or not st.checkbox("Did an in-range revision add error without review?", key="hp-quiet-revision"):
        return
    rows = []
    for first, lock, report, match, _ in pairs:
        actual = match.reported
        change, closest, rule = verdict(first, lock, actual)
        inside = not lock.range_distance(actual)
        status = "Yes" if inside and change == "Farther" and rule == "Quiet" else "No" if lock.review_when else "No rule"
        rows.append((first.ticker, labels[first.basis], first.end, "Inside" if inside else "Outside",
                     change, closest, rule, status))
    fields = ("Holding", "Measure", "End", "Reported", "Revised vs first", "Closest", "Rule", "Quiet extra error inside")
    st.html(view._wrap(view._table("Revisions checked against the filed result", fields, rows)))
    token = _scope("filed-revision", pairs)
    index = st.selectbox("Trace a range decision", range(len(rows)), key=token,
                         format_func=lambda i: " · ".join(rows[i][:3]))
    first, lock, report, match, parts = pairs[index]
    _show(st, first, lock, parts, match.reported)
    st.text(f"Actual · {view.exact_usd(match.reported)} · {lock.range_result(match.reported)}\n"
            f"Change in absolute error · {view.exact_usd(-match.error_saved(Decimal(first.usd)), signed=True)}",
            width="stretch")
    st.link_button(f"{first.ticker} · Verify the result for {first.end}", report.period.source_url,
                   key=_scope(token, index, "actual"))
