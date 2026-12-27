"""Private, append-only EPS hurdle assumptions bound to an immutable research save."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import re

from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_portfolio_valuation import _numbers
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.online_research_context_store import _timestamp, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import _list_directory, _read_list
from src.sec_research_review import _ticker


_FILE = "local.earnings-hurdles.json"
_SCHEMA = "earnings-hurdles-v1"
_WITH_OPERATING = "earnings-hurdles-v2"
_BAD = "Cannot verify private valuation assumptions"


def _now():
    return datetime.now(timezone.utc)


def anniversary(day, years):
    year = day.year + years
    return day.replace(year=year, day=min(day.day, monthrange(year, day.month)[1]))


@dataclass(frozen=True)
class Hurdle:
    ticker: str
    sec_cik: str
    snapshot_id: str
    snapshot_sha256: str
    years: int
    rate: float
    low: float
    high: float
    saved_at: str

    def __post_init__(self):
        _numbers(self.rate, self.low, self.high)
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v)
                       for v in (self.snapshot_id, self.snapshot_sha256))
                or not _utc_timestamp(self.saved_at) or type(self.years) is not int or not 1 <= self.years <= 10
                or self.rate <= -100 or not 0 < self.low < self.high <= 1_000_000):
            raise ValueError(_BAD)

    @property
    def identity(self):
        return self.ticker, self.sec_cik

    @property
    def inputs(self):
        return self.years, self.rate, self.low, self.high

    @property
    def operating(self):
        return None

    def matches(self, snapshot):
        return (self.identity == (snapshot["ticker"], snapshot["sec_cik"])
                and snapshot["profile_key"] == "local"
                and (self.snapshot_id, self.snapshot_sha256) == (snapshot["snapshot_id"], snapshot["snapshot_sha256"])
                and _timestamp(snapshot["observed_at"]) <= _timestamp(snapshot["saved_at"])
                <= _utc_timestamp(self.saved_at))


@dataclass(frozen=True)
class OperatingHurdle(Hurdle):
    revenue_m: float
    margin_pct: float
    shares_m: float

    def __post_init__(self):
        super().__post_init__()
        _numbers(*self.operating)
        if self.revenue_m <= 0 or self.shares_m <= 0:
            raise ValueError(_BAD)

    @property
    def operating(self):
        return self.revenue_m, self.margin_pct, self.shares_m


def _schema(rows):
    return _WITH_OPERATING if any(r.operating is not None for r in rows) else _SCHEMA


def _record(**fields):
    kind = OperatingHurdle if "revenue_m" in fields else Hurdle
    return kind(**fields)


def _read(fd):
    return read_history(fd, _FILE, _schema, _record, _now())


def saved_hurdles(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def save_hurdle(root, profile_revision, monitor_revision, revision, key, snapshot, inputs, *, operating=None):
    if (not positions_enabled("local") or not isinstance(inputs, tuple) or len(inputs) != 4
            or (operating is not None and (not isinstance(operating, tuple) or len(operating) != 3))):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        rows, actual = _read(fd)
        if (profile.unmatched or profile.revision != profile_revision or key not in {p.identity for p in profile.positions}
                or monitor_cache_revision(fd, "local") != monitor_revision or actual != revision):
            raise ValueError(_BAD)
        current = list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1], project_root=root, limit=1)
        now = _now()
        fields = (*key, snapshot["snapshot_id"], snapshot["snapshot_sha256"], *inputs, now.isoformat())
        record = Hurdle(*fields) if operating is None else OperatingHurdle(*fields, *operating)
        if (not current or not record.matches(current[0]) or (rows and _utc_timestamp(rows[-1].saved_at) >= now)
                or any(r.identity == key and r.snapshot_sha256 == record.snapshot_sha256
                       and r.inputs == inputs and r.operating == operating for r in rows)):
            raise ValueError(_BAD)
        # Use the pinned filing under the same lock as the save, even across UTC midnight.
        subject = current[0]["context"].get("peer_read_through") or {}
        base = _iso_date((subject.get("subject") or {}).get("period_end"))
        if not base or now.date() >= anniversary(base, record.years):
            raise ValueError(_BAD)
        updated = (*rows, record)
        publish_history(fd, _FILE, _schema(updated), updated)
        if _read(fd)[0] != (*rows, record):
            raise ValueError(_BAD)
        return record
