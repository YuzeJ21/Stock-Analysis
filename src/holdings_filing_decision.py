"""Reconcile the locked decision rule, model mix and contemporaneously recorded guidance."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_forecast_offsets import _money

TITLE = "How did the filing compare with what I knew?"


@dataclass(frozen=True)
class Reference:
    label: str
    low: Fraction | None
    high: Fraction | None
    source: guidance.Guidance | None = None

    def compare(self, actual):
        if self.low is None:
            return "Withdrawn", "—", "—"
        gap = actual - min(max(actual, self.low), self.high)
        if self.high == self.low:
            amount = _money(self.low)
            verdict = "Matched"
        else:
            amount = _money(self.low)+" to "+_money(self.high)
            verdict = "Inside"
        return amount, "Above" if gap > 0 else "Below" if gap < 0 else verdict, _money(gap, True)

    def rule(self, entry):
        if self.low is None or not entry.review_when:
            return "—"
        low, high = entry.test_result(self.low), entry.test_result(self.high)
        return "Depends on amount" if low != high else "Would trigger" if low else "Would stay quiet"


def references(item, records):
    entry = item.entry
    amount = Fraction(entry.usd)
    cases = [Reference("My estimate", amount, amount),
             Reference("DCF mix at lock", item.result.original, item.result.original)]
    if entry.low_usd:
        cases.append(Reference("My range", Fraction(entry.low_usd), Fraction(entry.high_usd)))
    if records is None:
        return cases
    first = guidance._at_lock(records, entry)
    latest = next((r for r in reversed(records) if r.identity == (entry.ticker, entry.sec_cik)
                   and (r.start, r.end, r.basis) == (entry.start, entry.end, entry.basis)
                   and _utc_timestamp(r.saved_at) < item.stamp), None)
    for label, row in (("Guidance at lock", first), ("Later guidance before filing", latest if latest != first else None)):
        if row:
            lo, hi = (None, None) if row.withdrawn else (Fraction(row.low), Fraction(row.high))
            cases.append(Reference(label, lo, hi, row))
    return cases


def render(st, root, item, token):
    try:
        records, _ = guidance.saved_guidance(root)
    except (ValueError, OSError, RecursionError):
        records = None
    entry = item.entry
    actual = Fraction(item.result.actual)
    cases = references(item, records)
    rows = [(case.label, *case.compare(actual), case.rule(entry)) for case in cases]
    st.text(f"{entry.ticker} · Filed sales {_money(actual)} · {entry.basis} · {entry.start} to {entry.end}",
            width="stretch")
    if entry.review_when:
        st.text(entry.test_label(item.result.actual, accepted_at=item.stamp), width="stretch")
    st.html(view._wrap(view._table(TITLE, ("Reference", "Amount", "Filed result", "Gap", "My review rule"), rows)))
    sides = {row[2] for row in rows}
    if {"Above", "Below"} <= sides:
        st.caption("The filing cleared one reference and fell short of another. Check which assumption your "
                   "original review rule was meant to test.")
    st.caption("For ranges the gap is zero inside the endpoints and otherwise uses the nearer endpoint. "
               "The rule column tests each reference against your original strict threshold. "
               "Only the filed result determines whether the rule was met.")
    if entry.reason:
        st.text("Locked explanation · "+entry.reason, width="stretch")
    if entry.alternative:
        st.text("Competing explanation · "+entry.alternative, width="stretch")
    sources = [case for case in cases if case.source]
    if not sources:
        st.caption("Cannot verify the guidance history." if records is None
                   else "No matching guidance recorded before filing acceptance.")
        return
    with st.expander("Review my guidance transcriptions"):
        for case in sources:
            g = case.source
            st.text(f"{case.label} · Published {g.published} · Recorded {g.saved_at}\n{g.wording}", width="stretch")
            st.link_button("Check source · "+g.published, g.source, key=_scope(token, g))
        st.caption("These are owner transcriptions. At lock uses only records saved strictly before the estimate. "
                   "An earlier publication date alone cannot move a later record into that comparison.")
