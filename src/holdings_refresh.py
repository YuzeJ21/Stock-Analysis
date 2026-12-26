"""One explicit, local batch of exact-issuer Workbench observations."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256

from src.company_research_notes import CompanyNotesScope, load_company_notes
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.hosted_access_control import WorkspaceAction
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_company_identity import build_price_filing_association, financial_identity_valid
from src.online_company_prices import fetch_online_company_prices
from src.online_peer_sources import SESSION_KEY as PEER_SESSION_KEY, get_online_peer_valuation
from src.online_peer_valuation import MAX_CANDIDATES
from src.online_research_context_store import list_research_contexts, save_research_context
from src.online_research_tools import build_online_research_context
from src.online_research_tools_ui import sec_request_identification
from src.online_sec_receipt import fetch_sec_json_receipt, usable_sec_identification
from src.personal_research_list import MAX_TRACKED_ISSUERS, TrackedIssuer, load_research_list
from src.sec_annual_history import fetch_sec_online_research_view
from src.source_request_status import source_request_message
from src.verified_workbench_evidence import _private_evidence_available, _verified_periods
from src.workspace_authorization import can_workspace_access, require_workspace_access
from src.workspace_evidence_policy import require_new_evidence_allowed


_DIRECTORY = "https://www.sec.gov/files/company_tickers.json"
_BACKOFF = {"rate_limited", "access_denied", "service_unavailable"}
_SOURCE_ERRORS = (OSError, RuntimeError, TypeError, ValueError, KeyError, AttributeError, OverflowError, IndexError)


@dataclass(frozen=True)
class RefreshResult:
    ticker: str
    status: str
    detail: str
    snapshot_id: str | None = None
    incomplete: bool = False


def _now():
    return datetime.now(timezone.utc)


def _check_scope(issuers, profile_key, project_root):
    if profile_key != "local" or not _private_evidence_available():
        raise ValueError("Local Research is required.")
    require_new_evidence_allowed(require_workspace_access(profile_key, WorkspaceAction.APPEND))
    tracked = load_research_list(profile_key, project_root=project_root)
    if (not 1 <= len(issuers) <= MAX_TRACKED_ISSUERS
            or any(not isinstance(item, TrackedIssuer) or item not in tracked for item in issuers)
            or len({item.sec_cik for item in issuers}) != len(issuers)):
        raise ValueError("Reopen the holdings review to check the current research list.")


def _directory_match(issuer, directory):
    """No issuer-specific request until the current directory agrees with the saved CIK."""
    payload = directory.get("payload")
    if not isinstance(payload, dict) or not 1 <= len(payload) <= 100_000:
        return False
    matches = [row.get("cik_str") for row in payload.values() if isinstance(row, dict)
               and str(row.get("ticker")).replace(".", "-") == issuer.ticker.replace(".", "-")]
    return (len(matches) == 1 and type(matches[0]) in (int, str)
            and str(matches[0]).zfill(10) == issuer.sec_cik)


def _peer_check(issuer, user_agent):
    state = {}
    try:
        get_online_peer_valuation(issuer.ticker, state, refresh_requested=True,
                                  expected_cik=issuer.sec_cik, user_agent=user_agent)
    except _SOURCE_ERRORS:
        return None
    return state.get(PEER_SESSION_KEY)


def _close(issuer, financial, pauses, *, prices=None):
    if "Yahoo" in pauses:
        return {}, None
    if prices is None:
        prices = fetch_online_company_prices(issuer.ticker, include_verified_session_close=True)
    if prices.get("transport_status") in _BACKOFF:
        pauses.add("Yahoo")
    day = _iso_date(prices.get("last_price_date"))
    if not day or not 0 <= (_now().date() - day).days <= CURRENT_MAX_AGE_DAYS:
        return {}, None
    association = build_price_filing_association(issuer.ticker, financial["companyfacts_identity"],
                                                 prices, financial.get("sec_listing_profile"))
    if association.get("status") != "matched_listing_association":
        return {}, None
    return prices, association


def _regression(previous, context, periods):
    """Compare the newest qualified filing of each kind at its own capture time."""
    observed = _utc_timestamp(previous["observed_at"])
    if observed > _utc_timestamp(context["observed_at"]):
        return "A newer observation is already saved."
    old = _verified_periods(previous, as_of=observed, current_only=True)
    latest = context["filing_inventory"]["latest"]
    for p in old:
        anchor = latest[p.kind]
        if not anchor or (anchor["period_end"], anchor["filed"]) < (p.end, p.filed):
            return "The SEC observation predates saved filing evidence."
        if anchor["accession"] == p.accession:
            incoming = periods.get(p.kind)
            if not incoming or not p.facts.keys() <= incoming.facts.keys():
                return "An existing filing lost verified fields. Previous research retained."

    # A new filing can warrant its own baseline during a quote outage. Do not
    # supersede a complete record just to repeat the same filing with fewer sources.
    if {p.kind: p.accession for p in old} == {k: p.accession for k, p in periods.items()}:
        old_close = previous["price_context"].get("last_price_date", "")
        new_close = context["price_context"].get("last_price_date", "")
        if new_close < old_close:
            return "No matching close as recent as the saved one. Previous research retained."
        if (new_close == old_close and previous["peer_read_through"]["status"] == "research_comparison"
                and context["peer_read_through"]["status"] != "research_comparison"):
            return "Same filings and close date. Previous peer comparison retained."
    return None


def _refresh_one(issuer, directory, pauses, *, profile_key, project_root, user_agent, include_peers,
                 sources=None, verify_positions=None):
    ticker, cik = issuer.ticker, issuer.sec_cik
    scope = dict(profile_key=profile_key, ticker=ticker, sec_cik=cik, project_root=project_root)
    if not _directory_match(issuer, directory):
        return RefreshResult(ticker, "held", "SEC directory identity missing, changed or ambiguous.")
    _check_scope((issuer,), profile_key, project_root)
    financial = fetch_sec_online_research_view(
        ticker, user_agent=user_agent, expected_cik=cik, ticker_map_receipt=directory,
        submissions_receipt=sources["submissions"] if sources is not None else None,
    )
    transport = financial.get("transport_status")
    if transport in _BACKOFF:
        pauses.add("SEC")
    identity = financial.get("companyfacts_identity")
    if (not financial_identity_valid(ticker, identity) or identity["sec_cik"] != cik
            or identity["association_payload_sha256"] != directory["payload_sha256"]):
        message = source_request_message("SEC", transport) or "SEC facts or issuer identity could not be verified."
        return RefreshResult(ticker, "held", message)
    try:
        # A failed or deferred Monitor quote must stay missing until another explicit check.
        prices, link = _close(issuer, financial, pauses, prices=sources.get("prices", {}) if sources is not None else None)
    except _SOURCE_ERRORS:
        prices, link = {}, None
    peers = None
    if include_peers and link and not pauses:
        if verify_positions:
            verify_positions()
        peers = _peer_check(issuer, user_agent)
    now = _now()
    notes = load_company_notes(CompanyNotesScope(profile_key, ticker, cik), project_root=project_root)
    context = build_online_research_context(financial, prices, peers, link, ticker=ticker,
        profile_key=profile_key, expected_cik=cik, as_of=now, notes=notes)
    periods = {p.kind: p for p in _verified_periods(context, as_of=now, current_only=True)}
    if not periods:
        return RefreshResult(ticker, "held", "No current annual or quarterly figures matched the SEC filings.")
    parts = []
    partial = False
    for kind, label in (("annual", "Annual"), ("quarterly", "Quarter")):
        if kind in periods:
            parts.append(f"{label} {periods[kind].end}")
        else:
            status = context["filing_coverage"]["current"].get(kind, {}).get("status", "unavailable")
            parts.append(f"{label} held ({status.replace('_', ' ')})")
            partial = True
    price = context["price_context"]
    if price["status"] == "inspection_only":
        parts.append(f"close {price['last_price_date']}")
    else:
        parts.append("close held")
        partial = True
    if include_peers:
        peer = context["peer_read_through"]
        if peer["status"] == "research_comparison":
            parts.append(f"{peer['peer_count']} industry references")
        else:
            parts.append("peer comparison held")
            partial = True
    detail = " · ".join(parts)

    _check_scope((issuer,), profile_key, project_root)
    latest = list_research_contexts(**scope, limit=1)
    if latest:
        previous = latest[0]["context"]
        if reason := _regression(previous, context, periods):
            return RefreshResult(ticker, "held", reason)
        if previous["source_revision"] == context["source_revision"]:
            return RefreshResult(ticker, "unchanged", detail, latest[0]["snapshot_id"], incomplete=partial)
    if verify_positions:
        verify_positions()
    saved = save_research_context(context, **scope)
    return RefreshResult(ticker, "partial" if partial else "saved", detail, saved["snapshot_id"], incomplete=partial)


def refresh_holdings(issuers, *, profile_key, project_root, user_agent, include_peers=False, progress=None,
                     research_sources=None, verify_positions=None, peer_issuers=()):
    """Check a bounded selection. The combined action reuses this click's exact Monitor sources."""
    _check_scope(issuers, profile_key, project_root)
    if (type(include_peers) is not bool or not isinstance(peer_issuers, tuple)
            or (peer_issuers and include_peers) or any(i not in issuers for i in peer_issuers)):
        raise ValueError("Verify the exact holdings selected for industry comparisons.")
    if not usable_sec_identification(user_agent):
        raise ValueError("SEC request identification is required.")
    if verify_positions:
        verify_positions()
    if research_sources is not None and not any("submissions" in row for row in research_sources.values()):
        return tuple(RefreshResult(i.ticker, "deferred", "No verified SEC filing check. Retry later.") for i in issuers)
    directory = fetch_sec_json_receipt(_DIRECTORY, user_agent=user_agent)
    if directory.get("status") != "ready":
        reason = source_request_message("SEC", directory.get("transport_status")) or "SEC directory unavailable."
        return tuple(RefreshResult(issuer.ticker, "held", reason) for issuer in issuers)
    rows, pauses = [], set()
    for index, issuer in enumerate(issuers, 1):
        if verify_positions:
            verify_positions()
        if progress:
            progress(index, issuer.ticker)
        sources = research_sources.get((issuer.ticker, issuer.sec_cik), {}) if research_sources is not None else None
        if "SEC" in pauses:
            row = RefreshResult(issuer.ticker, "deferred", "SEC access paused. Retry later.")
        elif sources is not None and "submissions" not in sources:
            row = RefreshResult(issuer.ticker, "deferred", "No verified SEC filing check. Retry later.")
        else:
            try:
                row = _refresh_one(issuer, directory, pauses, profile_key=profile_key, project_root=project_root,
                                   user_agent=user_agent, include_peers=include_peers or issuer in peer_issuers,
                                   sources=sources,
                                   verify_positions=verify_positions)
            except _SOURCE_ERRORS:
                row = RefreshResult(issuer.ticker, "held", "Research could not be verified or saved. Check this issuer in Workbench.")
        rows.append(row)
    return tuple(rows)


def render_holdings_refresh(st, issuers, *, profile_key, project_root, focus=None):
    """Refresh only after an explicit click. Avoid retaining transport payloads in the session."""
    if (not issuers or profile_key != "local" or not _private_evidence_available()
            or not can_workspace_access(profile_key, WorkspaceAction.APPEND)):
        return ()
    user_agent = sec_request_identification(st)
    key = "holdings-research-" + sha256(repr(issuers).encode()).hexdigest()[:16]
    if focus is not None:
        if focus not in issuers:
            return ()
        st.session_state[key + "-scope"] = focus
        st.session_state[key + "-peers"] = False
    if not user_agent:
        st.caption("Enter SEC request identification in Latest filings and prices to refresh financials.")
    with st.expander("Refresh company research", expanded=focus is not None):
        st.caption("Save verified SEC reports and matched Yahoo closes locally. Existing snapshots stay available.")
        choice = st.selectbox("Research scope", [None, *issuers], key=key + "-scope",
                              format_func=lambda item: f"{item.ticker} · CIK {item.sec_cik}" if item else "All holdings")
        if not user_agent:
            return ()
        include_peers = st.checkbox("Include industry comparisons", key=key + "-peers",
            help=f"Checks up to {MAX_CANDIDATES} candidates per company. This can take several minutes.")
        if not st.button("Refresh and save research", key=key + "-refresh"):
            return ()
        selected = issuers if not choice else (choice,)
        status = st.empty()
        try:
            results = refresh_holdings(selected, profile_key=profile_key, project_root=project_root,
                user_agent=user_agent, include_peers=include_peers,
                progress=lambda i, ticker: status.caption(f"Checking {ticker} · {i} of {len(selected)}"))
        except (OSError, ValueError):
            st.warning("Check SEC identification and the current tracked list, then retry.")
            return ()
        finally:
            status.empty()
        for result in results:
            label = "Saved partial research" if result.status == "partial" else result.status.capitalize()
            st.caption(f"{result.ticker} · {label} · {result.detail}")
        return results
