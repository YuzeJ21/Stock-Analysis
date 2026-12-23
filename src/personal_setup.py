"""Opt-in startup list from one SEC directory observation, with atomic confirmation."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import fcntl
from hashlib import sha256
from pathlib import Path

from src.company_sec_online_preview import _utc_timestamp
from src.online_company_identity import _mode_reason
from src.online_company_search import ONLINE_COMPANY_SESSION_KEY, _trusted_result
from src.personal_filing_check import clear_latest_sec_filing_check
from src.personal_refresh_store import _file_revision
from src.personal_research_list import (
    MAX_TRACKED_ISSUERS, TrackedIssuer, _MAX_LIST_BYTES, _list_directory, _publish_membership,
    _read_list, _search_issuers, personal_research_list_enabled,
)
from src.private_research_preferences import read_private_preferences
from src.providers import sec_company_discovery as directory
from src.sec_association_receipt import _json_object, _rows
from src.source_request_status import source_request_message
from src.workspace_authorization import selected_workspace_session
from src.workspace_evidence_policy import require_new_evidence_allowed


class DirectoryUnavailable(ValueError):
    """Only a fixed, public-safe status may cross the provider boundary."""

    def __init__(self, status):
        super().__init__(source_request_message("SEC company search", status)
                         or "The SEC directory could not be verified.")


@dataclass(frozen=True)
class Match:
    ticker: str
    cik: str
    status: str
    issuer: TrackedIssuer | None = None


@dataclass(frozen=True)
class Preview:
    root: Path
    tracked: tuple[TrackedIssuer, ...]
    revision: tuple | None
    matches: tuple[Match, ...]
    observed: str
    digest: str
    # Only the public SEC directory in this session. Never retain request headers or credentials.
    raw: bytes = field(repr=False)

    @property
    def additions(self):
        return tuple(match.issuer for match in self.matches if match.issuer is not None)


def _targets(profile_key, root):
    if profile_key != 'local' or not personal_research_list_enabled(profile_key) or _mode_reason('research'):
        raise ValueError('Private local setup unavailable')
    config = read_private_preferences(root, 'initial_companies.json')
    if not 1 <= len(config) <= MAX_TRACKED_ISSUERS:
        raise ValueError('Invalid setup size')
    for ticker, cik in config.items():
        TrackedIssuer(ticker, cik, ticker, 'sec_directory')  # Validate the proposed pair, never its title.
    if len(set(config.values())) != len(config):
        raise ValueError('Duplicate issuer')
    return tuple(config.items())


def _list_state(fd, profile_key):
    revision = _file_revision(fd, profile_key+'.json', _MAX_LIST_BYTES) if fd is not None else None
    return _read_list(fd, profile_key), revision


def _classify(targets, tracked, raw, observed, digest):
    if sha256(raw).hexdigest() != digest or not 0 < len(raw) <= directory.MAX_RESPONSE_BYTES:
        raise ValueError('Invalid SEC receipt')
    rows = _rows(_json_object(raw, 'Invalid SEC directory'))
    matches = []
    for ticker, cik in targets:
        candidates = [row for row in directory._candidates(rows, ticker.casefold(), 20) if row['ticker'] == ticker]
        session = {ONLINE_COMPANY_SESSION_KEY: dict(status='ready', source_url=directory.SEC_COMPANY_DIRECTORY_URL,
                   observed_at=observed, payload_sha256=digest, candidates=candidates)}
        valid = _search_issuers(session)
        issuer = None
        if not candidates:
            status = 'No exact ticker'
        elif len(valid) != 1:
            status = 'Ambiguous association'
        elif valid[0].sec_cik != cik:
            status = 'Different SEC issuer'
        elif any(item.ticker == ticker and item.sec_cik == cik for item in tracked):
            status = 'Already tracked'
        elif any(item.ticker == ticker or item.sec_cik == cik for item in tracked):
            status = 'Conflicts with an existing company'
        else:
            status = 'Ready to add'
            issuer = valid[0]
        matches.append(Match(ticker, cik, status, issuer))
    return tuple(matches)


def check_initial_companies(profile_key, *, project_root, user_agent, fetcher=None, as_of=None):
    root = Path(project_root).resolve()
    targets = _targets(profile_key, root)
    with _list_directory(root) as fd:
        if fd is not None:
            fcntl.flock(fd, fcntl.LOCK_SH)
        tracked, revision = _list_state(fd, profile_key)
    require_new_evidence_allowed(selected_workspace_session())
    raw = None

    def capture(url, agent):
        nonlocal raw
        response = (fetcher or directory._fetch_raw)(url, agent)
        if isinstance(response, tuple) and len(response) == 2:
            raw = response[0]
        return response

    # The existing provider validates identification, transport, date, schema, and every row.
    result = directory.search_sec_company_candidates(targets[0][0], user_agent=user_agent,
                                                     fetcher=capture, observed_at=as_of)
    if not _trusted_result(result):
        raise DirectoryUnavailable(result.get("transport_status") if isinstance(result, dict) else None)
    observed, digest = result['observed_at'], result['payload_sha256']
    matches = _classify(targets, tracked, raw, observed, digest)
    return Preview(root, tracked, revision, matches, observed, digest, raw)


def _fresh(preview, as_of=None):
    stamp = _utc_timestamp(preview.observed)
    now = as_of or datetime.now(timezone.utc)
    return stamp and timedelta(0) <= now-stamp <= timedelta(hours=24)


def confirm_initial_companies(preview, profile_key, *, project_root, as_of=None):
    root = Path(project_root).resolve()
    targets = _targets(profile_key, root)
    if not isinstance(preview, Preview) or preview.root != root or not _fresh(preview, as_of):
        raise ValueError('Check these companies again')
    matches = _classify(targets, preview.tracked, preview.raw, preview.observed, preview.digest)
    if matches != preview.matches or not preview.additions:
        raise ValueError('No verified additions or company selection changed')
    updated = (*preview.tracked, *preview.additions)
    if len(updated) > MAX_TRACKED_ISSUERS:
        raise ValueError('Insufficient space in the research list')
    with _list_directory(root, create=True) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if (_list_state(fd, profile_key) != (preview.tracked, preview.revision)
                or _targets(profile_key, root) != targets):
            raise ValueError('Research list changed')
        _publish_membership(fd, profile_key, preview.tracked, updated)
    return updated


def render_personal_setup(st, profile_key, *, project_root, tracked):
    if profile_key != 'local' or not personal_research_list_enabled(profile_key) or _mode_reason('research'):
        return
    key = 'private-company-setup'
    try:
        targets = _targets(profile_key, project_root)
    except FileNotFoundError:
        st.session_state.pop(key, None)
        return
    except (ValueError, OSError):
        st.session_state.pop(key, None)
        st.warning('The private setup list could not be verified. You can still search for individual companies.')
        return
    if set(targets) <= {(row.ticker, row.sec_cik) for row in tracked}:
        st.session_state.pop(key, None)
        return
    st.markdown('**Set up your saved shortlist**')
    st.caption(' · '.join(ticker for ticker, _ in targets) +
               ' — check the SEC directory once and review matches before adding them.')
    if st.button('Check shortlist with SEC', key=key+':check'):
        from src.online_research_tools_ui import sec_request_identification
        st.session_state.pop(key, None)
        agent = sec_request_identification(st)
        if not agent:
            st.info('Enter your name and contact in SEC access above, then check again.')
            return
        try:
            with st.spinner('Checking ticker and SEC issuer matches…'):
                st.session_state[key] = check_initial_companies(profile_key, project_root=project_root, user_agent=agent)
        except DirectoryUnavailable as error:
            st.warning(f"{error} No companies were added.")
            return
        except (OSError, ValueError):
            st.warning('The SEC directory could not be verified. No companies were added.')
            return
    preview = st.session_state.get(key)
    if not isinstance(preview, Preview):
        return
    if (preview.root != Path(project_root).resolve() or preview.tracked != tuple(tracked)
            or tuple((m.ticker, m.cik) for m in preview.matches) != targets or not _fresh(preview)):
        st.session_state.pop(key, None)
        st.info('The shortlist changed or the check expired. Check again before adding companies.')
        return
    st.caption(f'SEC company directory checked {preview.observed}. A directory match only confirms the ticker and CIK.')
    for match in preview.matches:
        name = f' · {match.issuer.title}' if match.issuer else ''
        st.text(f'{match.ticker}{name} · CIK {match.cik} · {match.status}')
    count = len(preview.additions)
    if not count:
        return
    if len(tracked) + count > MAX_TRACKED_ISSUERS:
        st.warning(f'This would exceed the limit of {MAX_TRACKED_ISSUERS} companies. Your list is unchanged.')
        return
    label = 'Confirm and track 1 company' if count == 1 else f'Confirm and track {count} companies'
    if st.button(label, key=key+':confirm:'+preview.digest):
        st.session_state.pop(key, None)
        try:
            confirm_initial_companies(preview, profile_key, project_root=project_root)
        except (OSError, ValueError):
            st.warning('Could not confirm this update. Reopen your research list and check the shortlist again.')
        else:
            clear_latest_sec_filing_check(st.session_state, profile_key)
            st.rerun()
