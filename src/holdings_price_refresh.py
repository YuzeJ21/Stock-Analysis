"""One explicit, private Monitor action for the tracked list and two comparison funds."""

import fcntl
from hashlib import sha256

from src.holdings_benchmarks import BENCHMARK_TICKERS, RESTORE_HISTORY, _MAX_BYTES, _filename, refresh_benchmarks
from src.holdings_profile import positions_enabled
from src.personal_filing_check import clear_latest_sec_filing_check, refresh_tracked
from src.personal_refresh_store import RefreshConflict, _file_revision, _revision, load_refresh, save_refresh
from src.personal_research_list import _list_directory


_RESULT = "portfolio-price-check-result"
_RETRY = "portfolio-price-check-retry"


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


def _refresh(tracked, *, profile_key, project_root, today, user_agent):
    if not positions_enabled(profile_key) or not tracked:
        raise ValueError("Private Monitor required")
    if not isinstance(user_agent, str) or not user_agent.strip() or not user_agent.isprintable():
        raise ValueError("SEC request identification required")
    scope = dict(profile_key=profile_key, project_root=project_root)
    # load_refresh checks the complete persisted list, including order and issuer identity.
    revision, previous = load_refresh(tracked=tracked, **scope)
    if not revision:
        raise RefreshConflict("Tracked list unavailable")
    results = refresh_tracked(tracked, previous or (), **scope, user_agent=user_agent)
    save_refresh(tracked=tracked, results=results, revision=revision, **scope)
    lines = []
    for row in results:
        attempt = row["_history"][-1]
        filing, price = (attempt[key].replace("_", " ") for key in ("filing_status", "price_status"))
        close_date = row.get("price", {}).get("date")
        suffix = f" · {close_date}" if close_date else ""
        lines.append(f"{row['ticker']} · SEC {filing} · Yahoo {price}{suffix}")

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


def render_price_refresh(st, tracked, *, profile_key, project_root, today):
    """Update the earlier Monitor panels on a single rerun after an explicit check."""
    from src.online_research_tools_ui import sec_request_identification

    previous = st.session_state.pop(_RESULT, None)
    retry = st.session_state.pop(_RETRY, None)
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
    st.caption(f"Check filings and closes for all {len(tracked)} tracked companies, including watchlist names, "
               "plus SPY and QQQ. Share counts and costs stay on this Mac.")
    if not st.button("Refresh tracked prices and benchmarks", key=key):
        return
    user_agent = sec_request_identification(st)
    if not user_agent or not user_agent.strip() or not user_agent.isprintable():
        st.warning("Enter SEC request identification in Latest filings and prices before refreshing.")
        return
    try:
        with st.spinner("Checking tracked filings, closes and benchmarks…"):
            lines, pending = _refresh(tracked, profile_key=profile_key, project_root=project_root,
                                      today=today, user_agent=user_agent)
    except RefreshConflict:
        st.warning("Another check or list edit finished first. Reopen Monitor to see the latest results.")
        return
    except (OSError, ValueError):
        st.warning("Could not verify or save the tracked checks. Check the private Monitor profile.")
        return
    clear_latest_sec_filing_check(st.session_state, profile_key)
    st.session_state[_RESULT] = (key, lines, _pending_revisions(pending, tracked, profile_key, project_root))
    st.rerun()
