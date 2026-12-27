"""Compare the guidance actually recorded before a forecast, valuation and quarterly filing."""
from decimal import Decimal

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_concentration import stock_exposure
from src.holdings_guidance import _result, recording_gap
from src.holdings_scenarios import scenario_weight


def plan_record(versions, saved, accepted):
    """Versions are the checked, chronological history for one issuer, period and revenue basis."""
    if saved >= accepted:
        return None
    at_plan = at_filing = None
    for row in versions:
        recorded = _utc_timestamp(row.saved_at)
        if recorded >= accepted:
            break
        if recorded < saved:
            at_plan = row
        at_filing = row
    return (at_plan, at_filing) if at_filing else None


def _retrospective(row):
    return _utc_timestamp(row.saved_at).date() >= _iso_date(row.end)


def _label(row):
    if not row:
        return "None on file"
    return row.interval + (" · Retrospective" if _retrospective(row) else "")


def render_revision_guidance(st, revisions, removed, guidance, versions):
    """Keep a missed pre-filing range beside the exact cases where a revised hurdle removed a rise."""
    rows, sources = [], []
    for key, cases in removed.items():
        if key not in guidance:
            continue
        review, latest = revisions[key]
        figure, _, locked, _ = guidance[key]
        if figure.entry.end != review.end:
            continue
        saved = _utc_timestamp(latest.previous.plan.saved_at)
        record = plan_record(versions[key], saved, review.accepted_at)
        earlier = record[0] if record else None
        if not earlier or earlier.withdrawn or _retrospective(earlier) or figure.reported >= Decimal(earlier.low):
            continue
        rows.append((key[0], review.end, view.exact_usd(figure.reported),
                     _result(locked, figure.reported) if locked else "None on file",
                     earlier.interval, _result(earlier, figure.reported), "Both P/Es" if len(cases) == 2 else cases[0]))
        sources.append(earlier)
    if not rows:
        return
    columns = ("Holding", "Quarter end", "Revenue", "vs guidance at lock", "At earlier valuation",
               "vs earlier range", "Growth rise removed")
    st.html(view._wrap(view._table("Revised valuations after a revenue shortfall against earlier guidance",
                                   columns, rows)))
    st.caption("Revenue missed the range on file before the earlier plan. With the same current earnings and "
               "close, the revised assumptions brought required growth back to or below its original level. "
               "What evidence supports that change? The original forecast comparison stays fixed.")
    for row in sources:
        st.link_button(f"Before revision · {row.ticker} · Published {row.published} · Recorded {row.saved_at}",
                       row.source, key=f"hp-plan-revision-{row.sec_cik}-{row.end}")


def range_change(at_plan, later, saved):
    """Compare both endpoints only across an uninterrupted history published after the UTC save day."""
    if not later:
        return "No later record"
    latest = later[-1]
    if _retrospective(latest):
        return "Retrospective"
    if any(recording_gap(row, saved) for row in later):
        return "Timing uncertain"
    if not at_plan:
        return "No prior range"
    if latest.withdrawn:
        return "Withdrawn" if not at_plan.withdrawn else "Withdrawn again"
    if at_plan.withdrawn or any(row.withdrawn for row in later):
        return "Reissued"
    low = Decimal(latest.low) - Decimal(at_plan.low)
    high = Decimal(latest.high) - Decimal(at_plan.high)
    if not low and not high:
        return "Same bounds"
    if not low:
        return "Lower ceiling" if high < 0 else "Higher ceiling"
    if not high:
        return "Lower floor" if low < 0 else "Higher floor"
    if low < 0:
        return "Both lower" if high < 0 else "Wider"
    return "Both higher" if high > 0 else "Narrower"


def render_plan_guidance(st, guidance, versions, estimates, displayed, values):
    """Use only the plans that survived the owner's valuation and release filters."""
    rows, details = [], []
    signals = {"Both lower": [], "Withdrawn": []}
    for key, (figure, _, locked, _) in guidance.items():
        change = displayed.get(key)
        review = estimates[key]
        if not change or figure.entry.end != review.end:
            continue
        saved = _utc_timestamp(change.plan.saved_at)
        record = plan_record(versions[key], saved, review.accepted_at)
        if not record:
            continue
        at_plan, at_filing = record
        if locked == at_plan == at_filing:
            continue
        result = "—"
        if at_plan and not at_plan.withdrawn and not _retrospective(at_plan):
            result = _result(at_plan, figure.reported)
        lock = _utc_timestamp(figure.entry.saved_at)
        records = [r for r in versions[key] if _utc_timestamp(r.saved_at) < review.accepted_at
                   and (r in (locked, at_plan) or _utc_timestamp(r.saved_at) >= min(lock, saved))]
        movement = range_change(at_plan, [r for r in records if _utc_timestamp(r.saved_at) >= saved], saved)
        if movement in signals and change.increases == 2:
            signals[movement].append(key)
        rows.append((key[0], review.end, _label(locked), _label(at_plan), _label(at_filing),
                     result, change.comparison, movement))
        details.append((key, lock, saved, review.accepted_at, records))
    if not rows:
        return
    labels = {"Both lower": "Both guidance bounds fell", "Withdrawn": "Guidance withdrawn"}
    for movement, keys in signals.items():
        if keys:
            weight = f" · {scenario_weight(stock_exposure(values, keys)[1])} of all stock value" if values else ""
            names = ", ".join(k[0] for k in keys)
            st.caption(f"{labels[movement]} after valuation save · {names}{weight} · "
                       "Required EPS growth rose at both exit multiples.")
    with st.expander("Which guidance changed around my valuation?"):
        columns = ("Holding", "Quarter end", "At forecast lock", "At valuation save", "Before SEC acceptance",
                   "Reported vs range at save", "EPS growth required", "Guidance since save")
        st.html(view._wrap(view._table("Revenue guidance when I saved my valuation", columns, rows)))
        st.caption("Each column uses the last transcription saved strictly before that event. "
                   "The valuation can predate the forecast. Records entered on or after quarter end are "
                   "retrospective and stay out of the range check. Your forecast keeps its original comparison. "
                   "Timing alone cannot explain why annual growth requirements changed.")
        st.caption("Guidance since save compares the endpoints through the last record before SEC acceptance. "
                   "A publication on or before the UTC save day entered later leaves timing uncertain. "
                   "A withdrawal breaks the comparison and does not imply a lower range.")
        for (ticker, cik), lock, saved, accepted, records in details:
            st.caption(f"{ticker} · Forecast locked {lock.isoformat()} · Valuation saved {saved.isoformat()} · "
                       f"SEC accepted {accepted.isoformat()}")
            for row in records:
                st.link_button(f"Plan evidence · {ticker} · {_label(row)} · Published {row.published} · "
                               f"Recorded {row.saved_at}", row.source,
                               key=f"hp-plan-guidance-{cik}-{row.end}-{row.published}")
