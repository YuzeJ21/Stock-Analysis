"""Aggregate locked range confidence without treating company forecasts as independent."""
from decimal import Decimal
from fractions import Fraction

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_thesis_filings import _SALES


def _upper(probabilities, k):
    # Remove j largest marginals. At least k events still imply at least k-j in the remainder.
    ordered = sorted(probabilities, reverse=True)
    return min(Fraction(100), *(Fraction(sum(ordered[j:]), k-j) for j in range(k)))


def bounds(chances):
    """Percent bounds for >= k misses. Apply the same upper bound to the complementary inside event."""
    misses = [100-p for p in chances]
    return [(k, 100-_upper(chances, len(chances)-k+1), _upper(misses, k)) for k in range(1, len(chances)+1)]


def _pct(value, upper):
    # Outward rounding keeps the displayed bounds inclusive even at recurring fractions.
    units = value * 100
    rounded = -(-units // 1) if upper else units // 1
    return f"{Decimal(rounded)/100:.2f}%"


def valid_group(plan, entries):
    if len(plan.links) < 2 or len(plan.links) != len(entries):
        return False
    cutoff = min(link.end for link in plan.links)
    if (max(link.start for link in plan.links) > cutoff
            or _utc_timestamp(plan.saved_at).date().isoformat() >= cutoff):
        return False
    for link, entry in zip(plan.links, entries, strict=True):
        if ((entry.ticker, entry.sec_cik, entry.start, entry.end) != (*link.identity, link.start, link.end)
                or _utc_timestamp(entry.saved_at).date().isoformat() >= cutoff or not entry.low_usd
                or not journal.matches_prediction(plan, link.identity, entry.basis)):
            return False
        if link.test.startswith("Revenue"):
            if entry.basis not in _SALES or Decimal(entry.low_usd) < 0:
                return False
        elif not link.test.startswith("Net income") or entry.basis != "NetIncomeLoss":
            return False
    return True


def render(st, plan, entries, token, *, reported=None):
    if len(plan.links) < 2 or not any(entry.range_confidence for entry in entries):
        return
    if not st.checkbox("Could several of my forecast ranges miss together?", key=token+"-range-risk"):
        return
    if not valid_group(plan, entries) or not all(entry.range_confidence for entry in entries):
        st.caption("Use overlapping quarters and a matching range with explicit confidence for every company. "
                   "The shared test and all forecasts must precede the first quarter end. Check changed evidence.")
        return
    chances = [int(entry.range_confidence) for entry in entries]
    expected = Decimal(sum(100-p for p in chances))/100
    actual = None
    if reported is not None:
        actual = sum(bool(e.range_distance(v)) for e, v in zip(entries, reported, strict=True))
    summary = f"Expected misses from my confidence estimates · {expected:.2f} across {len(entries)} companies"
    if actual is not None:
        summary += f"\nObserved outside the locked ranges · {actual} of {len(entries)}"
    st.text(summary, width="stretch")
    rows = []
    for k, low, high in bounds(chances):
        row = (str(k), _pct(low, False), _pct(high, True))
        rows.append((*row, "Yes" if actual >= k else "No") if actual is not None else row)
    fields = ("At least this many misses", "Lower bound", "Upper bound")
    if reported is not None:
        fields += ("Occurred",)
    st.html(view._wrap(view._table("Chance of simultaneous range misses", fields, rows)))
    st.caption("These bounds use your stated chances and allow any dependence between companies. A miss is "
               "strictly outside the locked range, separate from a business warning or a dollar rule. "
               "One reporting cycle cannot establish calibration, a common cause or a portfolio loss.")
    rows = []
    for i, (entry, chance) in enumerate(zip(entries, chances, strict=True)):
        row = (entry.ticker, entry.end, entry.basis, f"{chance}%", f"{100-chance}%")
        if reported is not None:
            amount = reported[i]
            rule = {True: "Fired", False: "Quiet", None: "No rule"}[entry.test_result(amount)]
            row += (view.exact_usd(amount), entry.range_result(amount), rule)
        rows.append(row)
    fields = ("Holding", "End", "Measure", "Inside", "Miss")
    if reported is not None:
        fields += ("Reported", "Range check", "Dollar rule")
    st.html(view._wrap(view._table("My linked range commitments", fields, rows)))
    with st.expander("How the bounds use my estimates"):
        st.caption("For at least k misses, divide the sum of individual miss chances by k. Leave out one "
                   "company at a time, starting with the largest chance, and reduce k by one each time. "
                   "Keep the smallest upper bound while k stays positive, capped at 100%. The lower bound "
                   "uses the same calculation for the opposite outcome of enough companies finishing inside. "
                   "The expected count is the sum of the miss probabilities.")
