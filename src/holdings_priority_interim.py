"""Quarterly signs for an open annual research priority, without resolving the annual test."""
from src import holdings_research_priority as memory, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_candidate_followthrough import aligned_quarters
from src.holdings_candidate_history import series
from src.holdings_candidate_outcomes import annual
from src.holdings_drivers import checked_annual_drivers
from src.holdings_fundamentals import _period_row, conflicting_facts
from src.holdings_reinvestment import _CASH, _disagrees
from src.holdings_shared_theses import ask_about_results


def original(basis, issuer, record, check, now, state, revision):
    """Rebuild the exact annual comparison from the current saved statement, even when a 10-Q is newer."""
    business = annual(issuer, record, check, now, state, revision)
    if not business or basis.key != (issuer.ticker, issuer.sec_cik):
        return False
    old, new = business.periods
    try:
        inventory = record.inventory
        context = record.saves[0]["context"]
        period = _period_row(context, new, business.periods, inventory)
        if memory.basis(basis.key, (period, business.accepted[-1])) != basis:
            return False
        disputed = conflicting_facts(record.saves, inventory, business.periods, now,
                                     annual_comparatives=True, independent_copies=True)
        if (any(name == "operating_income" for _, name in disputed)
                or basis.values[1] is not None and business.sales.prior_margin_pct is None):
            return False
        if basis.values[2] is not None:
            if any(name in _CASH for _, name in disputed):
                return False
            subject = dict(inventory["latest"]["annual"], ticker=issuer.ticker, sec_cik=issuer.sec_cik,
                           filing_ref=new.source_url)
            drivers = checked_annual_drivers(state, issuer, subject, inventory, revision, now)
            if _disagrees(drivers, new, False) or _disagrees(drivers, old, True):
                return False
        return True
    except (TypeError, ValueError, KeyError, AttributeError, ArithmeticError, RecursionError, IndexError):
        return False


def after_decision(priority, left, right):
    older = priority.candidate
    after = max(_utc_timestamp(p.accepted) for p in (older, priority.holding))
    pairs = aligned_quarters(left, right, older.start, older.end, older.definition, after)
    saved = _utc_timestamp(priority.saved_at)
    return tuple(pair for pair in pairs if all(_utc_timestamp(p.accepted) > saved for p in pair))


def _side(delta, above):
    if delta is None:
        return "Unknown"
    if not delta:
        return "Tied"
    return "Same direction" if (delta > 0) == above else "Opposite"


def _observation(pair, metrics):
    lines = []
    for metric in metrics:
        if memory.gap(pair, metric) is None:
            continue
        i = memory.METRICS.index(metric)
        unit = " percentage points" if i in (1, 2) else "%"
        measure = metric if i == 3 else "Year-over-year " + metric.lower()
        lines.append(f"{measure} was {pair[0].values[i]}{unit} for the candidate and "
                     f"{pair[1].values[i]}{unit} for the holding.")
    if lines:
        day = max(_utc_timestamp(p.accepted) for p in pair).date()
        return day, f"Quarter from {pair[0].start} to {pair[0].end}. " + " ".join(lines), ""


def render(st, priority, records, companies, checks, profile, now, prefix):
    histories = []
    for basis, record, company in zip((priority.candidate, priority.holding), records, companies, strict=True):
        if not original(basis, company, record, checks.get(basis.key, {}), now, st.session_state, profile.revision):
            st.caption(f"{basis.ticker} · Could not verify the saved annual comparison against current evidence. "
                       "The annual question stays open.")
            return
        histories.append(series(basis.key, record, now))
    pairs = after_decision(priority, *histories)
    if not pairs:
        st.caption("Need matched quarters from fiscal start with both latest filings accepted after your decision.")
        return
    token = _scope(prefix, priority, pairs, "interim")
    other = getattr(priority, "counter_metric", "")
    metrics = (priority.metric, other) if other else (priority.metric,)
    conditions = [(priority.metric, priority.above)]
    if other:
        conditions.append((other, priority.focus == priority.holding.ticker))
    st.caption("These quarters can challenge an explanation. Only a later pair of comparable annual reports can "
               "answer the annual question. No review date, focus or outcome changes.")
    rows, observations, labels = [], {}, {}
    for code, pair in zip("ABC", pairs):
        for metric, above in conditions:
            delta = memory.gap(pair, metric)
            rows.append((pair[0].end, "Revisit" if metric == priority.metric else "Other case",
                         metric, "Above" if above else "Below", view.pct(delta, unit=" pp"), _side(delta, above)))
        if observation := _observation(pair, metrics):
            observations[code] = observation
            labels[code] = f"the quarter ended {pair[0].end}"
    fields = ("Quarter end", "Reason", "Measure", "Candidate vs holding", "Actual gap", "Quarterly direction")
    st.html(view._wrap(view._table("Interim evidence for the annual research priority", fields, rows)))
    st.caption("The other case tests whether the company originally put second is still higher on its own measure. "
               "Only pairs with both acceptances strictly after the save appear. A quarter may have ended earlier. "
               "Missing measures stay unknown. Ties use displayed precision.")
    with st.expander("Check the quarters since this decision"):
        for pair in pairs:
            for p in pair:
                st.caption(f"{p.ticker} · {p.definition} · 10-Q accepted {p.accepted}")
                with st.container(horizontal=True):
                    for start, end, url in ((p.start, p.end, p.source), (p.prior_start, p.prior_end, p.prior_source)):
                        st.link_button(f"{p.ticker} · {start} to {end}", url, key=_scope(token, p.key, end))
    if observations and other and st.checkbox("Revisit both explanations with the new reports", key=token+"-recall"):
        for code, (day, text, _) in observations.items():
            st.text(f"{code} · Both available {day} UTC · {text}", width="stretch")
        st.caption("Review the two saved explanations below. Only the edited boxes and the observations above "
                   "go to this Mac’s on-device model on request. It may choose a question or abstain.")
        ask_about_results(st, token, observations, labels, "Reason for my earlier focus",
                          "Ask this Mac about the interim evidence", "hp-priority-interim-question",
                          drafts=(priority.why, priority.alternative))
