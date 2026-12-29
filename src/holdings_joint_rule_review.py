"""Find a joint counterexample that would pass every applicable forecast review threshold."""
from decimal import Decimal

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_explanation_ranges import _label
from src.holdings_forecast_feasibility import _figure, intervals, matching_entries
from src.holdings_joint_explanations import choices, connected, solve


def _constraints(options, entries, quiet, inside):
    limits = {}
    for level, entry in entries.items():
        if not (inside and entry.low_usd or quiet and entry.review_when):
            continue
        bands = [row[level] for row in options if level in row]
        lo, hi = min(a for a, _ in bands), max(b for _, b in bands)
        if inside and entry.low_usd:
            lo, hi = max(lo, Decimal(entry.low_usd)), min(hi, Decimal(entry.high_usd))
        if quiet and entry.review_when == "Below":
            lo = max(lo, Decimal(entry.review_usd))
        if quiet and entry.review_when == "Above":
            hi = min(hi, Decimal(entry.review_usd))
        if lo > hi:
            return None
        limits[level] = lo, hi
    return limits


def _example(options, target, entries, *, quiet, inside):
    limits = _constraints(options, entries, quiet, inside)
    if limits is None:
        return
    # Both sides of this extra choice carry the same limits, so every solution must respect them.
    bounded = [*options, limits, limits] if limits else options
    # The original is a closed box. It fails iff at least one projected extreme is outside it.
    # The competing side must then fit every figure of this investigation simultaneously.
    for k, (a, b) in options[target].items():
        spans = intervals(bounded, k, {})
        if not spans:
            return
        low, high = spans[0][0], spans[-1][1]
        if a <= low and high <= b:
            continue
        edge = low if low < a else high
        nodes = solve(bounded, {k: edge}).example
        common = {}
        for node in nodes:
            for level, (left, right) in bounded[node].items():
                if level in common:
                    left, right = max(left, common[level][0]), min(right, common[level][1])
                common[level] = left, right
        amounts = {k: edge}
        for level, (left, right) in common.items():
            point = Decimal(entries[level].usd) if level in entries else left
            amounts.setdefault(level, max(left, min(right, point)))
        return amounts


def _status(levels, ref, entries, inside):
    options = choices(levels)
    target = 2 * list(levels).index(ref)
    example = _example(options, target, entries, quiet=True, inside=inside)
    if example:
        return "The alternative can fit alone while every matching rule stays quiet.", example
    example = _example(options, target, entries, quiet=False, inside=inside)
    if example:
        return "Every compatible alternative-only outcome triggers at least one rule.", example
    return "No alternative-only outcome fits the linked ranges under these assumptions.", {}


def _figure_name(level, definitions):
    link, pair = definitions[level]
    return f"{link.ticker} · {_label(link, pair.basis)}"


def render(st, levels, plans, entries, refs, prefix, *, draft=None):
    definitions = {k: row for group in levels.values() for k, row in group.items()}
    if len({k[0] for k in definitions}) < 2 or not any(r.review_when for r in entries.values()):
        return
    key = _scope(prefix, tuple(levels), tuple(entries))
    title = "Could a shared result escape my review rules?"
    if draft is not None:
        # Forecast previews are one-shot form submissions. A new widget would close the preview.
        ref = max(refs, key=lambda r: _utc_timestamp(plans[r].saved_at))
        with st.expander(title):
            if len(refs) > 1:
                st.caption("Testing the latest matching explanation. Open each portfolio test to check the others.")
            _show(st, levels, plans, entries, definitions, ref, key, draft)
    elif st.checkbox(title, key=key+"-rules"):
        _show(st, levels, plans, entries, definitions, refs[0], key, draft)


def _show(st, levels, plans, entries, definitions, ref, key, draft):
    plan = plans[ref]
    count = sum(bool(v.review_when) for v in entries.values())
    st.text(f"{plan.links[0].start} to {plan.links[0].end} · {count} of {len(definitions)} figures have rules.\n"
            f"Original · {plan.event}\nAlternative · {plan.question}", width="stretch")
    has_ranges = any(e.low_usd for e in entries.values())
    inside = draft is None and has_ranges and st.checkbox(
        "Require results inside every available forecast interval", key=key+"-inside")
    message, amounts = _status(levels, ref, entries, inside)
    st.text(message)
    if draft is not None and has_ranges and amounts:
        bounded, _ = _status(levels, ref, entries, True)
        st.text("Inside all available forecast intervals · " + bounded)
    st.caption("One side of every linked investigation must fit. A shared figure takes the same value everywhere. "
               "Only strict dollar rules apply. Equality stays quiet. Missing rules and forecast points alone "
               "place no limits. These hypothetical results do not assess causes, likelihood or unmodeled outcomes.")
    if not amounts:
        return
    rows = []
    for k in definitions:
        value = amounts[k]
        entry = entries.get(k)
        source, test = "No matching rule", "Uncovered"
        if entry and entry.review_when:
            source = ("Draft" if k == draft else "Locked " + entry.saved_at) + " · " + entry.test_label()
            test = "Triggered" if entry.test_result(value) else "Quiet"
        rows.append((_figure_name(k, definitions), f"{value:,f}", source, test))
    st.html(view._wrap(view._table("One possible quarter across holdings",
                                  ("Figure", "Hypothetical result", "Review condition", "Outcome"), rows)))
    fits = []
    for name, group in levels.items():
        cases = [pair.fit(amounts[k], amounts[k]) for k, (_, pair) in group.items()]
        fit = next((x for x in cases if x != "Both"), "Both")
        figures = " · ".join(f"{_figure_name(k, definitions)} {case}" for k, case in zip(group, cases, strict=True))
        fits.append((plans[name].event, plans[name].question, figures, fit))
    st.html(view._wrap(view._table("How the same results fit each investigation",
                                  ("Original", "Alternative", "Individual fits", "Joint fit"), fits)))
    st.caption("This is one example. The first figure that can exclude the original uses a compatible extreme. "
               "Other figures use the nearest point to the forecast within that combination, or its low end "
               "when no estimate exists. The displayed rules and explanations remain unchanged.")


def saved(st, plan, plans, locks, now, prefix):
    if plan.links[0].end <= str(now.date()):
        return
    levels = connected(plan, plans)
    known = {_figure(row): row for row in locks if _utc_timestamp(row.saved_at) <= now}
    entries = matching_entries(levels, known)
    render(st, levels, plans, entries, [journal.reference(plan)], prefix)
