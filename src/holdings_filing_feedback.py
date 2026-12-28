"""Compare an owner-recalled starting amount and the locked forecast against one direct quarter."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view, holdings_test_review_store as memory
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_expectations import Expectation, MatchedEstimate
from src.holdings_fundamentals import HoldingPeriod
from src.verified_workbench_evidence import FilingPeriod


@dataclass(frozen=True)
class FilingOutcome:
    entry: Expectation
    reported: Decimal | None = None
    period: FilingPeriod | HoldingPeriod | None = None
    accepted_at: datetime | None = None

    def matched(self, cutoff):
        if (self.reported is not None and self.period and self.period.form == "10-Q"
                and (self.period.start, self.period.end) == (self.entry.start, self.entry.end)
                and self.accepted_at and _utc_timestamp(self.entry.saved_at) < self.accepted_at <= cutoff):
            return MatchedEstimate(self.entry, self.reported)


def _comparison(figure):
    entry = figure.entry
    previous = Decimal(entry.before_review_usd) if entry.before_review_usd else None
    locked_error = abs(figure.difference)
    earlier = error = "—"
    outcome = "No earlier amount"
    if previous is not None:
        earlier = view.exact_usd(previous)
        error = view.exact_usd(abs(figure.reported - previous))
        saved = figure.error_saved(previous)
        if previous == figure.target:
            outcome = "Unchanged"
        elif not saved:
            outcome = "Tie"
        else:
            outcome = f"{view.exact_usd(abs(saved))} {'closer' if saved > 0 else 'farther'}"
    return (entry.ticker, entry.end, figure.label, earlier, view.exact_usd(figure.target),
            view.exact_usd(figure.reported), error, view.exact_usd(locked_error), outcome)


def render_filing_feedback(st, outcomes, root, cutoff, *, selection=None):
    linked = [q for q in outcomes if q.entry.filing_review_ref and q.entry.end < cutoff.date().isoformat()
              and _utc_timestamp(q.entry.saved_at) <= cutoff]
    if not linked:
        return
    key = "hp-filing-feedback"
    if selection is not None:
        scope = (selection, [(q.entry, q.reported, q.accepted_at) for q in linked])
        key = "hp-post-filing-feedback-" + sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox("Did my filing reviews improve my forecasts?", key=key):
        return
    try:
        index = memory.filing_review_index(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Could not verify the original filing reviews. Forecast comparisons are still available.")
        return
    rows, choices, gaps = [], [], Counter()
    for quarter in linked:
        pair = memory.original_filing_review(quarter.entry, index)
        if not pair:
            gaps["original review unavailable"] += 1
            continue
        if not (figure := quarter.matched(cutoff)):
            gaps["current matching 10-Q needed"] += 1
            continue
        rows.append(_comparison(figure))
        choices.append((figure, quarter, *pair))
    if gaps:
        st.caption("Unscored · " + " · ".join(f"{n} {reason}" for reason, n in gaps.items()))
    if not rows:
        return
    if len(rows) > 1:
        reviews = {item.entry.filing_review_ref for item, _, _, _ in choices}
        filings = {(item.entry.sec_cik, q.period.accession) for item, q, _, _ in choices}
        changes = [item.error_saved(Decimal(item.entry.before_review_usd)) for item, _, _, _ in choices
                   if item.entry.before_review_usd and Decimal(item.entry.before_review_usd) != item.target]
        st.caption(f"{len(rows)} forecasts · {len(reviews)} distinct review{'s' if len(reviews) != 1 else ''} · "
                   f"{len(filings)} distinct 10-Q{'s' if len(filings) != 1 else ''}. "
                   "Forecasts can share evidence.")
        if changes:
            st.caption(f"Among {len(changes)} changed amounts · {sum(x > 0 for x in changes)} closer · "
                       f"{sum(x < 0 for x in changes)} farther · {changes.count(0)} tied.")
    columns = ("Holding", "Quarter end", "Figure", "Before review", "Locked", "Filed", "Earlier error",
               "Locked error", "Result")
    st.html(view._wrap(view._table("Forecasts after filing reviews", columns, rows)))
    st.caption("Errors are absolute differences from the same filed figure. The earlier amount was recalled "
               "when you locked the forecast. A smaller error alone cannot establish why it improved. "
               "A written follow-up still needs your judgment.")
    scope = [(item.entry.filing_review_ref, item.entry.saved_at, item.basis, q.period.accession)
             for item, q, _, _ in choices]
    token = sha256(repr((key, scope)).encode()).hexdigest()[:24]
    selected = 0 if len(rows) == 1 else st.selectbox(
        "Review the original reasoning", range(len(rows)), index=None,
        format_func=lambda i: " · ".join(rows[i][:3]), key="hp-filing-context-" + token)
    if selected is None:
        return
    figure, quarter, review, hypothesis = choices[selected]
    entry = figure.entry
    test = next(link.test for link in hypothesis.links if link.identity == review.identity)
    follow = f"\nNext test at review · {review.next_test}" if review.next_test else ""
    st.text(f"{hypothesis.event}\nWhat would disprove it · {test}\n{review.reading}\n"
            f"My interpretation · {review.saved_at[:10]} UTC · {review.interpretation}{follow}\n"
            f"At forecast lock · {entry.saved_at[:10]} UTC · {entry.filing_change}", width="stretch")
    if any(other.identity == review.identity and other.hypothesis_at == review.hypothesis_at
           and _utc_timestamp(review.saved_at) < _utc_timestamp(other.saved_at) <= cutoff
           for other, _ in index.values()):
        st.caption("A later review exists for this test. The interpretation above is the one linked at lock.")
    if entry.review_when:
        st.caption(entry.test_label(figure.reported, accepted_at=quarter.accepted_at))
    st.link_button(f"{entry.ticker} · Outcome 10-Q · {entry.end}", quarter.period.source_url,
                   key="hp-filing-outcome-" + token)
