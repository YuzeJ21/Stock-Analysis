"""Explicit, private checks for tracked prices, comparison funds and held-company research."""

import fcntl
from datetime import datetime, timezone
from hashlib import sha256

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_benchmarks import BENCHMARK_TICKERS, RESTORE_HISTORY, _MAX_BYTES, _filename, refresh_benchmarks
from src.holdings_profile import load_position_profile, positions_enabled
from src.online_sec_receipt import usable_sec_identification
from src.personal_filing_check import clear_latest_sec_filing_check, incomplete_issuer_scope, refresh_tracked
from src.personal_refresh_store import RefreshConflict, _file_revision, _revision, load_refresh, save_refresh
from src.personal_research_list import _list_directory


_RESULT = "portfolio-price-check-result"
_RETRY = "portfolio-price-check-retry"
_RESEARCH = "portfolio-financial-check"


def check_funds(tickers, *, profile_key, project_root, today, company_results=()):
    """Return messages, retryable funds and overall success. A restore cannot be retried online."""
    paused = any(row.get("_price_provider_paused") for row in company_results)
    try:
        failures = refresh_benchmarks(profile_key=profile_key, project_root=project_root, today=today,
                                      tickers=tickers, provider_paused=paused)
    except (OSError, ValueError):
        return (f"{' and '.join(tickers)} · Check failed.",), tickers, False
    lines = tuple(f"{ticker} · " + failures.get(ticker, "Yahoo history saved.") for ticker in tickers)
    pending = tuple(ticker for ticker in tickers if ticker in failures and failures[ticker] != RESTORE_HISTORY)
    return lines, pending, not failures


def _held_retry_scope(results, today, now):
    """Include SEC checks past the dashboard cutoff even when the close remains usable."""
    from src.holdings_dashboard import FILING_MAX_AGE

    cutoff = (now or datetime.now(timezone.utc)) - FILING_MAX_AGE
    expired = {(r["ticker"], r["sec_cik"]) for r in results
               if (stamp := _utc_timestamp(r.get("observed_at"))) and stamp < cutoff}
    return expired | incomplete_issuer_scope(results, today=today)


def _retry_holdings(st, tracked, issuers, profile_key, today, batch, now):
    """Offer incomplete or aged held checks from the exact saved Monitor view."""
    stored = st.session_state.get(f"personal-sec-filings:{profile_key}")
    if not stored or len(stored) != 3:
        return None
    names, results, revision = stored
    if (not revision or names != tuple((i.ticker, i.sec_cik) for i in tracked)
            or not results or not all(r.get("_history") for r in results)):
        return None
    missing = _held_retry_scope(results, today, now)
    selected = tuple(i for i in issuers if (i.ticker, i.sec_cik) in missing)
    if not selected:
        return None
    version = sha256(repr((revision, selected)).encode()).hexdigest()[:20]
    label = ", ".join(i.ticker for i in selected)
    if st.button(f"Retry holdings · {label}", key=f"{batch}-held-{version}",
                 help="Includes incomplete checks and SEC checks over 24 hours old. "
                      "Recheck filings, closes, stock splits and statements for these holdings only. "
                      "Skip funds, industry comparisons and other tracked companies."):
        return revision, selected
    return None


def _refresh(tracked, *, profile_key, project_root, today, user_agent, research_sources=None, held_retry=None,
             now=None):
    if not positions_enabled(profile_key) or not tracked:
        raise ValueError("Private Monitor required")
    if not usable_sec_identification(user_agent):
        raise ValueError("SEC request identification required")
    scope = dict(profile_key=profile_key, project_root=project_root)
    # load_refresh checks the complete persisted list, including order and issuer identity.
    revision, previous = load_refresh(tracked=tracked, **scope)
    if not revision:
        raise RefreshConflict("Tracked list unavailable")
    retry_scope = None
    if held_retry:
        expected, selected = held_retry
        retry_scope = {(i.ticker, i.sec_cik) for i in selected}
        if (revision != expected or not previous or not all(r.get("_history") for r in previous)
                or not retry_scope or not retry_scope <= _held_retry_scope(previous, today, now)):
            raise RefreshConflict("Monitor retry changed")
    results = refresh_tracked(tracked, previous or (), **scope, user_agent=user_agent,
                              research_sources=research_sources, retry_scope=retry_scope)
    save_refresh(tracked=tracked, results=results, revision=revision, **scope)
    lines = []
    for row in results:
        if retry_scope and (row["ticker"], row["sec_cik"]) not in retry_scope:
            continue
        attempt = row["_history"][-1]
        filing, price = (attempt[key].replace("_", " ") for key in ("filing_status", "price_status"))
        close_date = row.get("price", {}).get("date")
        suffix = f" · {close_date}" if close_date else ""
        lines.append(f"{row['ticker']} · SEC {filing} · Yahoo {price}{suffix}")

    if retry_scope:
        return tuple(lines), ()
    funds, pending, complete = check_funds(BENCHMARK_TICKERS, **scope, today=today, company_results=results)
    if not complete:
        lines.append("Company results were saved.")
    return (*lines, *funds), pending


def _pending_revisions(tickers, tracked, profile_key, project_root):
    """Bind each retry to the saved list and both fund sources, without reading price data."""
    if not tickers:
        return {}
    pending = {}
    try:
        with _list_directory(project_root) as fd:
            if fd is None:
                return {}
            fcntl.flock(fd, fcntl.LOCK_SH)
            revision = _revision(fd, profile_key, tracked)
            if not revision:
                return {}
            for ticker in tickers:
                try:
                    pending[ticker] = (revision[0], _file_revision(fd, _filename(ticker, "yahoo"), _MAX_BYTES),
                                       _file_revision(fd, _filename(ticker, "external"), _MAX_BYTES))
                except (OSError, ValueError):
                    continue
    except (OSError, ValueError):
        return {}
    return pending


def _verify_positions(tracked, issuers, revision, scope):
    profile = load_position_profile(tracked=tracked, **scope)
    if (not revision or profile.revision != revision or profile.unmatched or not profile.positions
            or tuple(row.identity for row in profile.positions) != tuple((i.ticker, i.sec_cik) for i in issuers)
            or any(i not in tracked for i in issuers)):
        raise RefreshConflict("Position sheet changed")


def _financials(selected, scope, user_agent, sources, verify, peer_issuers=()):
    from src.holdings_refresh import refresh_holdings

    try:
        results = refresh_holdings(selected, **scope, user_agent=user_agent, research_sources=sources,
                                   verify_positions=verify, peer_issuers=peer_issuers)
        verify()
    except (OSError, ValueError):
        return ("Reopen Monitor to check the current holdings and saved research.",), ()
    lines = tuple(f"{r.ticker} financials · {r.status.capitalize()} · {r.detail}" for r in results)
    pending = tuple(r.ticker for r in results if r.incomplete or r.status in {"held", "deferred"})
    return lines, pending


def render_price_refresh(st, tracked, *, profile_key, project_root, today, issuers=(), position_revision=None,
                         alert_settings=None, now=None):
    """Update the earlier Monitor panels on a single rerun after an explicit check."""
    from src.online_research_tools_ui import sec_request_identification

    previous = st.session_state.pop(_RESULT, None)
    retry = st.session_state.pop(_RETRY, None)
    research = st.session_state.pop(_RESEARCH, None)
    if not tracked or not positions_enabled(profile_key):
        return
    tracked = tuple(tracked)
    key = "hp-refresh-" + sha256(repr((project_root, profile_key, tracked, today)).encode()).hexdigest()[:20]
    if previous and previous[0] == key:
        _, lines, saved = previous
        current = _pending_revisions(saved, tracked, profile_key, project_root)
        pending = {t: rev for t, rev in current.items() if saved[t] == rev}
        if pending and retry == (key, pending):
            with st.spinner("Retrying benchmark prices…"):
                lines, retryable, _ = check_funds(tuple(pending), profile_key=profile_key,
                                                  project_root=project_root, today=today)
            pending = _pending_revisions(retryable, tracked, profile_key, project_root)
        for line in lines:
            st.caption(line)
        if pending:
            # Keep the action through ordinary reruns, never replay the click or stale result captions.
            st.session_state[_RESULT] = (key, (), pending)
            st.button(f"Retry {' and '.join(pending)} only", key=key + "-retry-" + "-".join(pending),
                      help="Request only these fund prices. Company checks and their history stay unchanged.",
                      on_click=st.session_state.__setitem__, args=(_RETRY, (key, pending)))
    user_agent = sec_request_identification(st)
    if not user_agent:
        st.caption("Before refreshing companies, open Latest filings and prices and enter your name and "
                   "contact for SEC requests. You can review saved evidence without entering anything.")
    issuers = tuple(issuers)
    combined = retry_financials = False
    held_retry = None
    peer_issuers = ()
    scope = dict(profile_key=profile_key, project_root=project_root)
    if issuers and position_revision:
        from src.online_peer_valuation import MAX_CANDIDATES

        batch = key + "-" + position_revision
        all_batch = batch + "-all-held"
        research_key = batch
        watched = tuple(i for i in issuers if alert_settings and (i.ticker, i.sec_cik) in alert_settings[1])
        peer_batch = None
        if watched:
            version = sha256(repr((watched, alert_settings[2])).encode()).hexdigest()[:20]
            peer_batch = batch + "-pe-" + version
            st.caption(f"Watched P/E adds industry comparisons for {', '.join(i.ticker for i in watched)}. "
                       f"Checks up to {MAX_CANDIDATES} candidates per stock and can take several minutes. "
                       "Your alert levels stay on this Mac.")
        if research and research[0].startswith(batch + "-pe-") and research[0] != peer_batch:
            st.caption("Watched P/E settings changed. Check today’s coverage before running a new comparison.")
        elif research and research[0] in (batch, peer_batch, all_batch):
            _, details, tickers = research
            for line in details:
                st.caption(line)
            selected = tuple(i for i in issuers if i.ticker in tickers)
            if selected:
                retry_peers = (selected if research[0] == all_batch else
                               tuple(i for i in selected if i in watched and research[0] == peer_batch))
                retry_key = research[0] if retry_peers else batch
                st.session_state[_RESEARCH] = (retry_key, (), tickers)
                action = "Retry financials + P/E" if retry_peers else "Retry financials only"
                retry_financials = st.button(
                    f"{action} · {', '.join(tickers)}", key=retry_key + "-retry-" + "-".join(tickers),
                    help="Recheck these companies in Workbench. Monitor history and benchmarks stay unchanged.",
                )
                if retry_financials:
                    peer_issuers = retry_peers
                    research_key = retry_key
        st.caption(f"Check filings and closes for all {len(tracked)} tracked companies plus SPY and QQQ. "
                   f"The full refresh also saves financials for {len(issuers)} holdings. Shares and costs stay on this Mac.")
        with st.container(horizontal=True):
            combined = st.button("Refresh my portfolio", key=batch, type="primary")
            if watched and st.button("Refresh portfolio + watched P/E", key=peer_batch):
                combined = True
                peer_issuers = watched
                research_key = peer_batch
            prices = st.button("Refresh tracked prices and benchmarks", key=key)
            held_retry = _retry_holdings(st, tracked, issuers, profile_key, today, batch, now)
        if len(watched) < len(issuers):
            with st.expander("Collect annual P/E evidence for all holdings"):
                st.caption(f"Adds industry comparisons for {', '.join(i.ticker for i in issuers)} to the full refresh. "
                           f"Checks up to {MAX_CANDIDATES} candidates per holding and can take several minutes. "
                           "P/E requires verified annual earnings and matching prices. Alert settings stay unchanged.")
                if st.button("Refresh portfolio + P/E for all holdings", key=all_batch):
                    combined = True
                    peer_issuers = issuers
                    research_key = all_batch
    else:
        st.caption(f"Check filings and closes for all {len(tracked)} tracked companies, including watchlist names, "
                   "plus SPY and QQQ. Share counts and costs stay on this Mac.")
        prices = st.button("Refresh tracked prices and benchmarks", key=key)
    if not (combined or prices or retry_financials or held_retry):
        return
    if not user_agent:
        st.warning("Enter SEC request identification in Latest filings and prices before refreshing.")
        return

    def verify():
        _verify_positions(tracked, issuers, position_revision, scope)
        if peer_issuers and research_key == peer_batch:
            from src.holdings_alert_rules import load_rules

            if load_rules(project_root) != alert_settings:
                raise RefreshConflict("P/E watch list changed")

    try:
        if combined or retry_financials or held_retry:
            verify()
        if retry_financials:
            with st.spinner("Retrying financials for the selected holdings…"):
                details = _financials(selected, scope, user_agent, None, verify, peer_issuers)
                st.session_state[_RESEARCH] = (retry_key, *details)
            st.rerun()
        targets = held_retry[1] if held_retry else issuers
        sources = {(i.ticker, i.sec_cik): {} for i in targets} if combined or held_retry else None
        with st.spinner("Retrying holdings…" if held_retry else "Checking tracked filings, closes and benchmarks…"):
            lines, pending = _refresh(tracked, **scope, today=today, user_agent=user_agent,
                                      research_sources=sources, held_retry=held_retry, now=now)
    except RefreshConflict:
        st.warning("Another check, list edit or position change finished first. Reopen Monitor to see the latest results.")
        return
    except (OSError, ValueError):
        st.warning("Could not verify or save the tracked checks. Check the private Monitor profile.")
        return
    clear_latest_sec_filing_check(st.session_state, profile_key)
    funds = (st.session_state.get(_RESULT, (None, (), {}))[2] if held_retry
             else _pending_revisions(pending, tracked, profile_key, project_root))
    st.session_state[_RESULT] = (key, lines, funds)
    if combined or held_retry:
        with st.spinner("Checking financial statements for your holdings…"):
            details, failed = _financials(targets, scope, user_agent, sources, verify, peer_issuers)
            action = research_key
            if held_retry and (outstanding := st.session_state.get(_RESEARCH)):
                # Preserve independent statement failures and outstanding opt-in P/E comparisons.
                action, _, prior = outstanding
                remaining = {i.ticker for i in issuers if i.ticker in prior
                             and (i not in targets or action == all_batch or (action == peer_batch and i in watched))}
                failed = tuple(i.ticker for i in issuers if i.ticker in remaining or i.ticker in failed)
            st.session_state[_RESEARCH] = (action, details, failed)
    st.rerun()
