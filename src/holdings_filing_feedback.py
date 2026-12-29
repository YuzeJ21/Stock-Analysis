"""Compare an owner-recalled starting amount and the locked forecast against one direct quarter."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view, holdings_test_review_store as memory
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_expectations import Expectation, MatchedEstimate, _BASES, _direct_quarter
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


def _error_table(st, title, rows):
    columns = ("Holding", "Quarter end", "Figure", "Before review", "Locked", "Filed", "Earlier error",
               "Locked error", "Result")
    st.html(view._wrap(view._table(title, columns, rows)))
    st.caption("Errors are absolute differences from the same filed figure. The earlier amount was recalled "
               "when you locked the forecast. A smaller error alone cannot establish why it improved. "
               "A written follow-up still needs your judgment.")


@dataclass(frozen=True)
class FollowUpEvidence:
    observations: tuple
    operating: dict


def render_first_forecast(st, item, *, entries, issuers, snapshots, inventories, checks, coverage, incomplete, now,
                          tests_for, valuation=None, linked_review=None):
    """Choose the first linked fiscal period before checking availability. Never skip to a better result."""
    from src.holding_disclosures import original_period_filing
    from src.holdings_post_earnings import _checked_inventory

    if entries is None:
        st.caption("Forecast history unavailable. The original question remains open.")
        return None
    key = item.review.identity
    linked = [e for e in entries if e.filing_review_ref == item.reference and (e.ticker, e.sec_cik) == key
              and _utc_timestamp(item.review.saved_at) <= _utc_timestamp(e.saved_at) <= now]
    if not linked:
        st.caption("No forecast linked to this review. Assess the written test separately.")
        return ()
    end = min(e.end for e in linked)
    first = tuple(e for e in linked if e.end == end)
    issuer = issuers[key]
    quarter = None
    if key not in incomplete and end < now.date().isoformat():
        checked = _checked_inventory(issuer, inventories.get(key), checks.get(key, {}), coverage.get(key), now)
        anchor = original_period_filing(checked, end) if checked else None
        if anchor and anchor["form"] == "10-Q":
            quarter, _ = _direct_quarter(issuer, snapshots.get(key), checked, now, end)
            if quarter and (quarter.period.accession != anchor["accession"]
                            or quarter.accepted_at != _utc_timestamp(anchor["accepted_at"])):
                quarter = None
    rows, measured = [], []
    st.markdown("**First quarter linked to this review**")
    for entry in first:
        st.text(f"{_BASES[entry.basis]} · {end} · Locked {entry.saved_at[:10]} UTC · "
                f"{view.exact_usd(Decimal(entry.usd))}\n{entry.filing_change}", width="stretch")
        figure = None
        if quarter and quarter.matches(entry) and entry.basis not in quarter.conflicts:
            outcome = FilingOutcome(entry, quarter.figures[entry.basis], quarter.period, quarter.accepted_at)
            figure = outcome.matched(now)
        if entry.review_when:
            st.caption(entry.test_label(figure.reported if figure else None, today=now.date(),
                                        accepted_at=quarter.accepted_at if figure else None))
        if figure:
            rows.append(_comparison(figure))
            if entry.measure_ref:
                measured.append(figure)
            if entry.low_usd:
                st.caption(f"{entry.range_label} · {entry.range_result(figure.reported)}")
        elif end >= now.date().isoformat():
            st.caption("Waiting for the quarter to close.")
        else:
            st.caption("Unscored · A current matching 10-Q is required for this figure.")
    price = links = None
    operating = {}
    if rows:
        _error_table(st, "First linked forecast quarter", rows)
        st.link_button(f"{key[0]} · Follow-up 10-Q · {end}", quarter.period.source_url,
                       key="hp-follow-result-" + item.reference)
        if measured:
            from src.holdings_operating_test import render_operating_test

            checked = tests_for(measured)
            for figure in measured:
                st.markdown(f"**Operating condition behind {figure.label.lower()}**")
                if figure.entry in checked:
                    operating[figure.entry] = checked[figure.entry]
                render_operating_test(st, figure, checked.get(figure.entry), prefix=f"hp-follow-{item.reference}-")
        if valuation:
            price = valuation(issuer, quarter.accepted_at, item.reference, inventory=inventories.get(key),
                              check=checks.get(key, {}), status=coverage.get(key), now=now)
        if linked_review:
            links = linked_review(item, first, quarter)
    # Renew the owner's approval whenever the observations behind this view change.
    return FollowUpEvidence((first, quarter if rows else None, price, links), operating)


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
    _error_table(st, "Forecasts after filing reviews", rows)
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
    st.text(f"{hypothesis.event}\nWhat would disprove it · {test}\n{review.reading}\n"
            f"My interpretation · {review.saved_at[:10]} UTC · {review.interpretation}{review.follow_up}\n"
            f"At forecast lock · {entry.saved_at[:10]} UTC · {entry.filing_change}", width="stretch")
    if any(other.identity == review.identity and other.hypothesis_at == review.hypothesis_at
           and _utc_timestamp(review.saved_at) < _utc_timestamp(other.saved_at) <= cutoff
           for other, _ in index.values()):
        st.caption("A later review exists for this test. The interpretation above is the one linked at lock.")
    if entry.review_when:
        st.caption(entry.test_label(figure.reported, accepted_at=quarter.accepted_at))
    st.link_button(f"{entry.ticker} · Outcome 10-Q · {entry.end}", quarter.period.source_url,
                   key="hp-filing-outcome-" + token)
