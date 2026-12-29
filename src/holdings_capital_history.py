"""Explicit, private common-equity assumptions for one verified annual operating model."""
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import re

from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_dcf_progress import verified_dcf
from src.holdings_equity_stress import Capital
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import _list_directory, _read_list
from src.sec_research_review import _ticker

_FILE = "local.common-capital.json"
_SCHEMA = "common-capital-v1"
_BAD = "Cannot verify private capital assumptions"


def _now():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Entry:
    ticker: str
    sec_cik: str
    period: str
    snapshot_id: str
    snapshot_sha256: str
    model_saved: str
    assets: str
    claims: str
    shares: str
    basis: str
    saved_at: str

    def __post_init__(self):
        model, stamp = _utc_timestamp(self.model_saved), _utc_timestamp(self.saved_at)
        end = _iso_date(self.period)
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik) or not model or not stamp
                or not end or not end < model.date() or model > stamp
                or any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v)
                       for v in (self.snapshot_id, self.snapshot_sha256))):
            raise ValueError(_BAD)
        Capital(self.assets, self.claims, self.shares, self.basis)

    @property
    def capital(self):
        return Capital(self.assets, self.claims, self.shares, self.basis)

    @property
    def identity(self):
        return self.ticker, self.sec_cik

    def matches(self, key, case):
        return (self.identity == key and self.period == case.filing["period_end"]
                and self.model_saved == case.saved and self.snapshot_id == case.snapshot_id
                and self.snapshot_sha256 == case.snapshot_sha256)


def _read(fd):
    rows, revision = read_history(fd, _FILE, _SCHEMA, Entry, _now())
    last = {}
    for r in rows:
        if last.get(r.snapshot_sha256) == r.capital:
            raise ValueError(_BAD)
        last[r.snapshot_sha256] = r.capital
    return rows, revision


def history(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def save(root, key, capital, case, context, state, sheet, monitor, revision):
    if not positions_enabled("local") or type(capital) is not Capital:
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        rows, current = _read(fd)
        now = _now()
        if (current != revision or profile.revision != sheet or not profile.confirmed or profile.unmatched
                or key not in {p.identity for p in profile.positions} or key not in context["issuers"]
                or monitor != monitor_cache_revision(fd, "local")
                or rows and _utc_timestamp(rows[-1].saved_at) >= now):
            raise ValueError(_BAD)
        versions = list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1],
                                          project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
        fresh, issue = verified_dcf(key, versions, dict(context, now=now), state, sheet)
        record = Entry(*key, case.filing["period_end"], case.snapshot_id, case.snapshot_sha256, case.saved,
                       capital.assets, capital.claims, capital.shares, capital.basis, now.isoformat())
        latest = next((r for r in reversed(rows) if r.matches(key, case)), None)
        if (issue or not fresh or not record.matches(key, fresh) or fresh.model != case.model
                or latest and latest.capital == capital):
            raise ValueError(_BAD)
        updated = (*rows, record)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[0] != updated:
            raise ValueError(_BAD)
        return record
