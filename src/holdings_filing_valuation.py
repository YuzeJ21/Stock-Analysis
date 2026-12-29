"""Replay an owner's valuation at a checked quarter without backdating revised assumptions."""
from hashlib import sha256

from src import holdings_growth_review as growth
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_concentration import stock_values
from src.holdings_scenarios import _hold, _scenario_key
from src.holdings_sessions import close_time, trading_day
from src.monitor_brief import research_values


def _plans(records, key, accepted, now):
    # Private history is in save order. Select first, verify second. Never silently step over a failed save.
    before, later = None, []
    for plan in records:
        if plan.identity != key:
            continue
        stamp = _utc_timestamp(plan.saved_at)
        if stamp < accepted:
            before = plan
        elif accepted < stamp <= now:
            later.append(plan)
    return before, later


def filing_close(profile, result, accepted, now):
    """Use the complete confirmed sheet and a common close strictly after acceptance."""
    if not profile.confirmed or profile.unmatched or _hold(result):
        return None
    positions = {(p["ticker"], p["sec_cik"]): p for p in result["positions"]}
    day = _iso_date(result["as_of"])
    if (not trading_day(day) or not accepted < close_time(day) <= now
            or profile.as_of != result["positions_as_of"]
            or len(positions) != len(result["positions"])
            or {p.identity: p.shares for p in profile.positions} != {k: p["shares"] for k, p in positions.items()}):
        return None
    return close_time(day)


def render_filing_valuation(st, issuer, accepted, reference, *, profile, result, history, now, project_root,
                            inventory, check, status):
    key = issuer.ticker, issuer.sec_cik
    if not filing_close(profile, result, accepted, now):
        return None
    positions = {(p["ticker"], p["sec_cik"]): p for p in result["positions"]}
    if key not in positions:
        return None
    prefix = "hp-follow-value-" + _scenario_key(result, True, (profile.revision, reference, accepted))
    if not st.checkbox("Check the valuation saved before this 10-Q", key=prefix):
        return None
    try:
        records, _ = growth.saved_hurdles(project_root)
        before, later = _plans(records, key, accepted, now)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify the private valuation history.")
        return None
    if not before:
        st.caption("No valuation saved before SEC acceptance of this 10-Q.")
        return None

    def replay(plan):
        return growth.compare_growth(issuer, plan, history.get(key, ()), inventory, check, status, profile.as_of, now)

    original, reason = replay(before)
    if not original:
        st.caption(f"Cannot verify the last plan saved before SEC acceptance. {reason}")
        return None
    if original.current["price_date"] != result["as_of"] or original.current["price"] != positions[key]["close"]:
        st.caption("The checked valuation and portfolio need the same closing price and date.")
        return None
    st.caption(f"{key[0]} · Last plan before SEC acceptance on {accepted:%Y-%m-%d %H:%M:%S} UTC · "
               f"{original.comparison}. Results may have been public earlier. The quarterly result alone "
               "cannot explain a change in annual EPS requirements or your assumptions.")
    values = stock_values(result["positions"])
    changes = {key: original}
    growth._growth_table(st, changes, values, prefix=prefix)
    growth.render_operating_plan_review(st, changes, changes, research_values(result), widget_key=prefix + "-operating",
                                        pre_filing=True)
    return render_later_plans(st, original, later, replay, values, prefix=prefix)


def render_later_plans(st, original, later, replay, values, *, prefix):
    """Inspect a revision without changing which plan predates the quarter's acceptance."""
    before = original.plan
    changes = {before.identity: original}
    receipt = prefix, original, tuple(later)
    if not later:
        return receipt
    token = sha256(repr((before, later)).encode()).hexdigest()[:24]
    index = st.selectbox("Compare with a plan saved after SEC acceptance", range(len(later)), index=len(later)-1,
                         format_func=lambda n: f"{n+1} of {len(later)} · {later[n].saved_at[:19]} UTC",
                         key=f"{prefix}-revision-{token}")
    revised, _ = replay(later[index])
    if not revised:
        st.caption("Cannot verify the selected later plan. The earlier plan remains available.")
    elif (original.end, original.remaining) != (revised.end, revised.remaining):
        st.caption("Plans have different exits or remaining periods. Review each separately.")
    elif original.current != revised.current:
        st.caption("Both plans need the same close and annual earnings evidence.")
    elif growth._revised(revised.plan, before):
        growth.render_revision_pairs(st, [(original, revised)], changes, values, pre_filing=True)
    else:
        st.caption("The annual price and exit multiple assumptions are unchanged.")
    if revised and bool(before.operating) != bool(revised.plan.operating):
        st.caption("Only one plan includes operating assumptions. An operating revision cannot be measured.")
    return receipt, index, revised
