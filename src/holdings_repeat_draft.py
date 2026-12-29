"""Rehearse the annual downside replay before the owner locks a next-quarter sales range."""
from decimal import Decimal

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_daily_repeat import before_lock
from src.holdings_fundamentals import latest_snapshot, quarter_sources
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_repeat_next import _interval, _unchecked, prepare
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision

TITLE = "Would my draft catch a repeat sales shortfall?"


def _comparison(profile, draft, context, state, saves):
    key = draft.ticker, draft.sec_cik
    if not draft.low_usd or Decimal(draft.low_usd) < 0:
        return
    prior = before_lock(profile, key, draft, saves, context, state)
    if not prior:
        return
    case, item, result, matched = prior
    year = matched[0].year
    if year.reports[-1].accepted_at >= _utc_timestamp(draft.saved_at):
        return
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    try:
        test = prepare(*matched, result.revised, (draft,), (), context["issuers"][key], source,
                       case.inventory, context["now"])
    except ValueError:
        return
    digest = _scope(key, case.snapshot_sha256, case.saved, item.old, item.current, item.saved, result,
                    test.prior, test.maximum, test.start, test.end)
    return digest, test, result, item, case.saved


def preview(st, profile, draft, guide, context):
    source = context["snapshots"].get((draft.ticker, draft.sec_cik))
    if not source:
        return ()
    latest = latest_snapshot(source)
    saves = (latest, *getattr(source, "retained", ()))
    result = _comparison(profile, draft, context, st.session_state, saves)
    if not result:
        return ()
    digest, test, row, annual, saved = result
    low, high = Decimal(draft.low_usd), Decimal(draft.high_usd)
    ranges = [("Draft", low, high)]
    if guide:
        ranges.append(("Draft and guidance", max(low, Decimal(guide.low)), min(high, Decimal(guide.high))))
    rows = []
    for label, left, right in ranges:
        eligible = min(right, test.maximum)
        outside = _unchecked(draft, left, eligible)
        rows.append((label, _interval(left, right), _interval(left, eligible), _interval(*outside)))
    st.html(view._wrap(view._table(TITLE, ("Test", "Sales USD", "Nearer lower path", "Of those, no trigger"), rows)))
    st.text(f"DCF saved {saved} · Annual target {view.money(row.target)} · Repeat {view.money(row.revised)}\n"
            f"Earlier growth error {view.pct(row.error_pp, unit=' pp')} · Next sales through "
            f"{view.exact_usd(test.maximum)} are nearer the lower path.", width="stretch")
    st.caption("The lower path repeats last year’s growth error. Both paths use last year’s quarterly sales share. "
               "Intervals include both ends in whole cents, exclude a midpoint tie and stop at remaining annual sales. "
               "Equality at your rule stays quiet. Without a rule every amount stays quiet. "
               "Edit your draft and preview again to compare. Nothing has been locked.")
    with st.expander("Check the model and sales periods behind this draft"):
        for filing in (annual.old, annual.current):
            st.link_button(f"10-K · {filing['period_end']}", filing["source_url"], key=digest+filing["period_end"])
        for q in (*row.quarters, test.prior):
            st.link_button(f"10-Q · {q.period.end}", q.period.source_url, key=digest+q.period.end)
    return profile.revision, _monitor_revision(st), digest


def still_matches(root, fd, profile, draft, context, now, state, receipt):
    sheet, monitor, digest = receipt
    if (not context or state is None or sheet != profile.revision or monitor_cache_revision(fd, "local") != monitor):
        return False
    saves = list_research_contexts(profile_key="local", ticker=draft.ticker, sec_cik=draft.sec_cik,
                                   project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
    result = _comparison(profile, draft, dict(context, now=now), state, saves)
    return bool(result and result[0] == digest)
