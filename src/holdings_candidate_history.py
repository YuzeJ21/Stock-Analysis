"""Test today's research criteria against uninterrupted, matched filing periods."""
from datetime import timedelta
from decimal import Decimal

from src import holdings_research_priority as memory, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_candidate_changes import _score
from src.holdings_fundamentals import _period_row, _source_retained, _without_disputes, conflicting_facts
from src.online_filing_context import validated_filing_inventory
from src.online_research_context_store import _validate_snapshot
from src.verified_workbench_evidence import _verified_periods


def _supplier(period, retained, checked, observed):
    """An annual comparative can come from a newer 10-K. Its date is that filing's acceptance."""
    if not _source_retained(period, retained, checked):
        return
    anchors = [r for r in checked["periods"][period.kind] if r["accession"] == period.accession]
    if len(anchors) != 1:
        return
    anchor = anchors[0]
    if (anchor["form"] != period.form or original_period_filing(checked, anchor["period_end"]) != anchor
            or (period.end != anchor["period_end"] and (period.form != "10-K" or period.end > anchor["period_end"]))):
        return
    accepted = _utc_timestamp(anchor["accepted_at"])
    if accepted and accepted <= observed:
        return accepted


def _series(key, record, now):
    if not record.statement or not record.saves or not record.inventory:
        return ()
    latest, _ = record.statement
    scope = dict(ticker=key[0], sec_cik=key[1], profile_key="local")
    snapshot, *others = record.saves
    context = _validate_snapshot(snapshot, scope=scope)["context"]
    checked = validated_filing_inventory(record.inventory, ticker=key[0], expected_cik=key[1],
                                         as_of=now, allow_historical=True)
    observed = _utc_timestamp(context["observed_at"])
    if (not checked or not observed <= _utc_timestamp(snapshot["saved_at"]) <= now
            or observed > _utc_timestamp(checked["observed_at"]) or not latest.comparison_window):
        return ()
    periods = [p for p in _verified_periods(context, as_of=observed, current_only=False)
               if p.form == latest.form and p.currency == latest.currency]
    disputed = conflicting_facts(others, checked, periods, now, annual_comparatives=True, independent_copies=True)
    periods = [_without_disputes(p, {field for end, field in disputed if end == p.end}) for p in periods]
    history = []
    end = latest.end
    saved = context["filing_inventory"]
    while len(history) < 3:
        found = [p for p in periods if p.end == end]
        if len(found) != 1 or not (accepted := _supplier(found[0], saved, checked, observed)):
            break
        period = _period_row(context, found[0], periods, checked)
        if not period.comparison_window or period.revenue_label != latest.revenue_label:
            break
        prior = [p for p in periods if p.end == period.prior_end]
        if len(prior) != 1 or not (base := _supplier(prior[0], saved, checked, observed)):
            break
        if base > accepted or (base == accepted and prior[0].accession != period.accession):
            break
        basis = memory.basis(key, (period, accepted))
        if not history and basis != memory.basis(key, record.statement):
            break
        if history and accepted > _utc_timestamp(history[-1].accepted):
            break
        history.append(basis)
        end = str(_iso_date(period.start) - timedelta(days=1))
    return tuple(history)


def series(key, record, now):
    try:
        return _series(key, record, now)
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError, AttributeError):
        return ()


def matched(candidate, holding):
    result = []
    for left, right in zip(candidate, holding):
        if left.window != right.window:
            break
        result.append((left, right))
    return tuple(result)


def verdict(criteria, pairs):
    status = [_score(criteria, pair) for pair in pairs]
    if not status or status[0] == "Unknown":
        return "Unknown"
    if len(status) == 1 or status[1] == "Unknown":
        return f"{status[0]} now · no complete prior test"
    if status[0] != status[1]:
        return "Newly meets" if status[0] == "Meets" else "No longer meets"
    count = 3 if len(status) == 3 and status[0] == status[2] else 2
    return f"{status[0]} in last {count} periods"


def _detail(st, pairs, criteria, token):
    rows = []
    for pair in pairs:
        tests = criteria.compare(pair)
        rows.append((pair[0].end, pair[0].prior_end, _score(criteria, pair),
                     *(view.pct(value, unit=" pp") if value is not None else "—" for value, _ in tests.values())))
    fields = ("Period end", "Year ago", "Result", *criteria.compare(None))
    st.html(view._wrap(view._table("Matched business differences over time", fields, rows)))
    if len(pairs) > 1:
        rows = []
        for name, (_, minimum) in criteria.compare(None).items():
            column = memory.METRICS.index(name)
            gaps = [memory.gap(pair, name) for pair in pairs]
            changes = []
            for new, old in zip(pairs[0], pairs[1], strict=True):
                a, b = new.values[column], old.values[column]
                changes.append(view.pct(Decimal(a)-Decimal(b), unit=" pp") if None not in (a, b) else "—")
            weakest = min(gaps) if None not in gaps else None
            dates = ", ".join(p[0].end for p, g in zip(pairs, gaps, strict=True) if g == weakest)
            rows.append((name, *changes, view.pct(minimum, unit=" pp"),
                         view.pct(weakest, unit=" pp") if weakest is not None else "—",
                         dates if weakest is not None else "Incomplete"))
        fields = ("Measure", *(f"{b.ticker} change" for b in pairs[0]), "My minimum", "Smallest gap", "When")
        st.html(view._wrap(view._table("What changed the business gap?", fields, rows)))
        st.caption("The first two columns of changes compare each company's latest measure with its preceding "
                   "value. The smallest gap is the highest minimum met in every shown period for that measure.")
    with st.expander("Inspect the sources for each period"):
        for pair in pairs:
            for item in pair:
                st.caption(f"{item.ticker} · {item.definition} · {item.form} accepted {item.accepted}")
                for start, end, url in ((item.start, item.end, item.source),
                                        (item.prior_start, item.prior_end, item.prior_source)):
                    st.link_button(f"{item.ticker} · {start} to {end}", url, key=_scope(token, item.key, item.end, end))


def render(st, records, comparisons, criteria, now, token, *, root, basket=None):
    if not comparisons or not st.checkbox("Did the business advantage last?", key=token+"-durability"):
        return
    histories = {key: series(key, record, now) for key, record in records.items()}
    pairs = {(a, b): matched(histories[a], histories[b]) for a, b in comparisons}
    rows = []
    for (a, b), group in pairs.items():
        rows.append((a[0], b[0], group[0][0].form if group else "—", len(group),
                     verdict(criteria, group), *(p[0].end for p in group), *(["—"]*(3-len(group)))))
    fields = ("Candidate", "Holding", "Form", "Matched", "Today's criteria", "Latest", "Previous", "Earlier")
    st.html(view._wrap(view._table("Business criteria across consecutive periods", fields, rows)))
    st.caption("Today's filter applied retrospectively to up to three consecutive years or direct quarters. "
               "Annual comparisons may use earlier years repeated in a later filing. One miss fails a period. "
               "Passing requires every measure. Gaps, different fiscal windows or reporting changes stop the sequence. "
               "No missing fourth quarter is inferred.")
    available = [k for k, group in pairs.items() if group]
    if not available:
        st.caption("No matched history. Check the most recent filings and their year-ago comparisons.")
        return
    from src.holdings_candidate_trial import render as render_trial
    render_trial(st, root, pairs, criteria, now, token)
    if basket:
        from src.holdings_candidate_coverage import render as render_coverage
        render_coverage(st, pairs, criteria, *basket, now, token)
    choice = st.selectbox("Inspect the source of a business gap", available,
                          format_func=lambda k: f"{k[0][0]} vs {k[1][0]}", key=_scope(token, available))
    _detail(st, pairs[choice], criteria, _scope(token, choice))
