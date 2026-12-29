"""Find alternative-only amounts a single strict dollar review condition would leave unflagged."""
from dataclasses import replace
from decimal import Decimal

from src import holdings_review as view
from src.holdings_staggered_results import bands


def alternatives(pair):
    return tuple(b for b in bands(pair, sales=pair.basis != "NetIncomeLoss") if b.fit == "Alternative only")


def unflagged(band, entry):
    """Equality is quiet under both possible review directions. Preserve open prediction boundaries."""
    if not entry.review_when:
        return band
    limit = Decimal(entry.review_usd)
    if entry.review_when == "Above":
        if band.low > limit or band.low == limit and not band.left:
            return
        if limit < band.high:
            return replace(band, high=limit, right=True)
    else:
        if band.high < limit or band.high == limit and not band.right:
            return
        if limit > band.low:
            return replace(band, low=limit, left=True)
    return band


def separating_rule(pairs):
    """Find an outer edge that never fires within any original range, including endpoints."""
    pieces = [b for pair in pairs for b in alternatives(pair)]
    if not pieces:
        return "No alternative-only amounts"
    low = min(p.values[0] for p in pairs)
    high = max(p.values[1] for p in pairs)
    if all(b.high < low or b.high == low and not b.right for b in pieces):
        return "Below " + view.exact_usd(low)
    if all(b.low > high or b.low == high and not b.left for b in pieces):
        return "Above " + view.exact_usd(high)
    return "No single one-sided rule"


def _rows(pair, entry):
    pieces = alternatives(pair)
    if not pieces:
        return [("None", "—", "—")]
    rows = []
    for piece in pieces:
        gap = unflagged(piece, entry)
        if gap is None:
            rows.append((piece.label(), "All flagged", "—"))
            continue
        inside = gap.touches(Decimal(entry.low_usd or entry.usd), Decimal(entry.high_usd or entry.usd))
        rows.append((piece.label(), gap.label(), "Yes" if inside else "No"))
    return rows


def render(st, entry, matches, *, result=None):
    """Call only for exact issuer, period and monetary concept matches."""
    pairs = [p for _, _, p in matches]
    if not pairs:
        return
    selected = entry.test_label() or "No review rule"
    st.text(f"{entry.ticker} · {selected} · Alternative-only results in USD", width="stretch")
    rows = []
    for _, plan, pair in matches:
        original = any(entry.test_result(v) for v in pair.values[:2])
        for values in _rows(pair, entry):
            rows.append((plan.event, *values, "Yes" if original else "No"))
    fields = ("Explanation", "Only alternative fits", "Unflagged", "Gap touches my range or point",
              "Rule flags any original value")
    st.html(view._wrap(view._table(f"{entry.ticker} · Review gaps between explanations", fields, rows)))
    st.text("One rule covering every alternative-only result and leaving every original range quiet · "
            + separating_rule(pairs), width="stretch")
    st.caption("Square brackets include the endpoint. Parentheses exclude it. At the review threshold "
               "the rule stays quiet. These checks use the full explanation ranges, even outside your forecast. "
               "An example rule can also flag results fitting neither explanation. No rule changes automatically.")
    if result and len(pairs) == 1:
        _, plan, pair = matches[0]
        link = plan.links[plan.identities.index((entry.ticker, entry.sec_cik))]
        _, fit = pair.assess(link, result.test)
        if fit == "Alternative only":
            hit = entry.test_result(result.test.after)
            status = {True: "The rule triggered.", False: "The rule did not trigger.", None: "There was no rule."}
            st.text(f"Only the alternative range fit the filing. {status[hit]} "
                    "What would you want to notice next time?")
