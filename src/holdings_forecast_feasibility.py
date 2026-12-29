"""Project a connected set of saved explanation ranges onto the owner's current forecast."""
from decimal import Decimal
from itertools import pairwise

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_explanation_ranges import _label
from src.holdings_joint_explanations import choices, connected, implications


def _figure(entry):
    return (entry.ticker, entry.sec_cik), entry.start, entry.end, entry.basis


def matching_entries(levels, amounts):
    fixed = {}
    for items in levels.values():
        for key in items:
            identity, start, end, measure, basis = key
            figure = identity, start, end, basis
            if measure != "operating margin" and figure in amounts:
                fixed[key] = amounts[figure]
    return fixed


def context(plans, matches, draft, locks, cutoff):
    if not matches:
        return {}, None, {}
    levels = connected(matches[0][1], plans)
    amounts = {_figure(r): r for r in locks if _utc_timestamp(r.saved_at) <= cutoff}
    amounts[_figure(draft)] = draft
    fixed = matching_entries(levels, amounts)
    target = next((k for k, row in fixed.items() if row is draft), None)
    fixed.pop(target, None)
    return levels, target, fixed


def intervals(options, target, results):
    """For a given amount, a side that excludes it forces the opposite side and all its implications."""
    _, reach, impossible = implications(options, results)
    if any(a and b for a, b in zip(impossible[::2], impossible[1::2], strict=True)):
        return ()
    restrictions = [(row[target], reach[i ^ 1]) for i, row in enumerate(options) if target in row]
    endpoints = sorted({n for band, _ in restrictions for n in band})
    originals = sum(1 << n for n in range(0, len(options), 2))

    def feasible(amount):
        forced = 0
        for (low, high), consequences in restrictions:
            if not low <= amount <= high:
                forced |= consequences
        # Any consistent implication-closed partial assignment extends to a complete choice.
        return not (forced & (forced >> 1) & originals)

    # Each solution is an intersection of closed intervals. Between neighboring endpoints
    # membership cannot change. Check endpoints separately to retain isolated amounts.
    spans = []
    for left, right in pairwise(endpoints):
        if feasible((left + right) / 2):
            if spans and spans[-1][1] == left:
                spans[-1] = (spans[-1][0], right)
            else:
                spans.append((left, right))
        elif (not spans or spans[-1][1] < left) and feasible(left):
            spans.append((left, left))
    if endpoints and (not spans or spans[-1][1] < endpoints[-1]) and feasible(endpoints[-1]):
        spans.append((endpoints[-1], endpoints[-1]))
    return tuple(spans)


def _text(bands):
    if not bands:
        return "None"
    return " or ".join(f"{a:,f} to {b:,f}" if a != b else f"Only {a:,f}" for a, b in bands)


def preview(st, draft, levels, target, fixed, plans):
    if not target or (len(levels) < 2 and not fixed):
        return
    options = choices(levels)
    point = Decimal(draft.usd)
    low = Decimal(draft.low_usd or draft.usd)
    high = Decimal(draft.high_usd or draft.usd)
    labels = {k: _label(link, pair.basis) for items in levels.values() for k, (link, pair) in items.items()}
    st.markdown("**Which amounts fit the linked investigations together?**")
    rows = []
    scenarios = [("Predictions alone", {})]
    if fixed:
        scenarios.append(("With locked amounts", {k: Decimal(v.usd) for k, v in fixed.items()}))
    for name, amounts in scenarios:
        bands = intervals(options, target, amounts)
        inside = any(a <= point <= b for a, b in bands)
        common = [(max(low, a), min(high, b)) for a, b in bands if a <= high and low <= b]
        rows.append((name, _text(bands), "Fits" if inside else "Outside",
                     _text(common) if draft.low_usd else "No range entered"))
    fields = ("Assumptions", "Possible amounts · USD", "My point", "Inside my range · USD")
    st.html(view._wrap(view._table("Forecast amounts compatible across investigations", fields, rows)))
    st.caption(f"One explanation from each of {len(levels)} investigations must work at the same time. "
               "Each amount shown has at least one compatible combination. Different amounts may need different "
               "explanations. These are consistency checks on your assumptions, not reported facts.")
    if rows[-1][1] == "None":
        st.text("No change to this amount alone can reconcile the other assumptions. Which one needs another look?")
    elif rows[-1][2] == "Outside" and draft.low_usd and rows[-1][-1] != "None":
        st.text("Part of your range fits even though the point does not. What would distinguish those outcomes?")
    with st.expander("Inspect linked predictions and existing locks"):
        details = []
        for ref, definitions in levels.items():
            st.text(f"Saved {plans[ref].saved_at}\nOriginal · {plans[ref].event}\nAlternative · {plans[ref].question}",
                    width="stretch")
            for k, (link, pair) in definitions.items():
                a, b, c, d = pair.values
                st.text(f"{link.ticker} · {labels[k]} · Original {a:,f} to {b:,f} · Alternative {c:,f} to {d:,f}",
                        width="stretch")
        for k, entry in fixed.items():
            details.append((entry.ticker, labels[k], entry.saved_at, view.exact_usd(Decimal(entry.usd))))
        if details:
            st.html(view._wrap(view._table("Other locked points held fixed",
                                          ("Holding", "Figure", "Locked", "Amount"), details)))
            st.caption("Only matching dollar points for these exact fiscal dates and definitions constrain this "
                       "comparison. This reconstruction uses current records, regardless of which was saved first.")
