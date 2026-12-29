"""Use one previous pair interpretation as optional, local context for a draft."""
from datetime import timedelta

from src import holdings_gap_memory as memory, holdings_hypothesis_store as hypotheses
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import load_disclosures
from src.holdings_business_history import _scope
from src.holdings_daily_notes import _signature, current_pairs
from src.holdings_gap_evidence import readings
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_pair_forecasts import comparisons, detail
from src.holdings_thesis_filings import _SALES, filing_prediction
from src.holdings_watchlist_fit import WatchlistResearch, latest_statement
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision


def _options(profile, summaries, rows, notes, key, basis, context):
    current = {k: v for k, v in summaries.items() if k not in context["incomplete"]}
    for group, note, pair in current_pairs(profile, current, rows, notes):
        own = next((x for x in pair if x.identity == key), None)
        prediction = own and filing_prediction(own.test)
        if not prediction or _utc_timestamp(note.saved_at) >= context["now"]:
            continue
        subject = prediction[0]
        if not ((subject == "revenue" and basis in _SALES) or (subject == "net sales" and basis == "SalesRevenueNet")
                or (subject == "net income" and basis == "NetIncomeLoss")):
            continue
        other = next(x for x in pair if x != own)
        yield f"{note.left} / {note.right} · {note.saved_at}", (group, note, own, other)


def options(root, profile, summaries, key, basis, context):
    if not profile.confirmed or profile.unmatched or len(summaries) < 2:
        return {}
    try:
        notes, _ = memory.history(root)
        if not notes:
            return {}
        rows, _ = hypotheses.load_hypotheses(root)
        return dict(_options(profile, summaries, rows, notes, key, basis, context))
    except (OSError, ValueError, RecursionError):
        return {}


def _review(selected, watchlist, draft, now):
    group, note, own, other = selected
    case = next(comparisons(own, note, watchlist, (draft,), now), None)
    if not case or case.result:
        return None
    peer = readings(other, note, watchlist, now)[1][0]
    if peer and peer.reports[-1].accepted_at >= _utc_timestamp(draft.saved_at):
        peer = None
    evidence = _scope(group, note, case.test, _signature(case.first), _signature(peer))
    return case, peer, evidence


def preview(st, profile, selected, watchlist, draft, now):
    result = _review(selected, watchlist, draft, now)
    if not result:
        st.warning("No matching first later 10-Q and pre-lock baseline for this definition. Check dates and coverage "
                   "or clear the pair comparison to save an independent estimate.")
        return ()
    case, peer, evidence = result
    group, note, own, other = selected
    memory._show(st, note, "Earlier interpretation")
    st.text(group.event, width="stretch")
    st.caption("Historical prices have not been rechecked. The following observations come from the first "
               "10-Q public after your note for each company. Only this draft company's figures drive the preview.")
    for link, answer in ((own, case.first), (other, peer)):
        st.text(f"{link.ticker} · {link.test}\n" + (answer.text if answer else "No comparable result verified."),
                width="stretch")
        if answer:
            with st.container(horizontal=True):
                for r in answer.reports:
                    st.link_button(f"{link.ticker} · Inspect {r.period.end}", r.period.source_url,
                                   key=_scope(evidence, link.identity, r.period.end))
    detail(st, case, evidence)
    return note.saved_at, profile.revision, _monitor_revision(st), evidence, group.group[2]


def still_matches(root, fd, profile, draft, context, now, receipt):
    stamp, sheet, monitor, evidence, keys = receipt
    if (not context or not profile.confirmed or profile.unmatched or profile.revision != sheet
            or monitor_cache_revision(fd, "local") != monitor or not set(keys) <= context["issuers"].keys()):
        return False
    rows, _ = hypotheses._read(fd)
    notes, _ = memory._read(fd, rows)
    versions, watchlist = {}, {}
    for key in keys:
        issuer = context["issuers"][key]
        saved = list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1],
                                       project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
        versions[key] = saved
        check = context["checks"].get(key, {})
        status = context["coverage"].get(key)
        inv = context["inventories"].get(key)
        observed = _utc_timestamp(check.get("filing_success_at"))
        if (not saved or not observed or key in context["incomplete"]
                or not timedelta() <= now - observed <= timedelta(hours=24)):
            continue
        statement, issue = latest_statement(issuer, saved[0], inv, check, status, now, history=saved)
        record = WatchlistResearch(statement, issue, tuple(saved), inv, coverage=status)
        watchlist[key] = issuer, None, lambda record=record: record
    summaries, _ = load_disclosures([context["issuers"][k] for k in keys], profile_key="local", project_root=root,
                                    today=now.date(), inventories=context["inventories"], versions=versions,
                                    unavailable=context["incomplete"])
    choices = _options(profile, summaries, rows, notes, (draft.ticker, draft.sec_cik), draft.basis, context)
    selected = next((item for _, item in choices if item[1].saved_at == stamp), None)
    result = selected and _review(selected, watchlist, draft, now)
    return bool(result and result[-1] == evidence)
