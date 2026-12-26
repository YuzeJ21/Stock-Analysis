"""Private owner transcriptions of quarterly operating measures and their corrections."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
import fcntl
import re
from urllib.parse import urlsplit

from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import _source
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.personal_research_list import _list_directory, _read_list
from src.sec_research_review import _ticker
from src.verified_workbench_evidence import _PERIOD_DAYS


UNITS = ("Count", "USD", "USD millions", "Percent", "Units in millions")
TIMINGS = ("During quarter", "Quarter end")
_FILE = "local.business-readings.json"
_SCHEMA = "business-readings-v1"
_BAD = "Cannot verify private operating measures"


def _now():
    return datetime.now(timezone.utc)


def _text(value, limit):
    return isinstance(value, str) and 1 <= len(value) <= limit and value.strip() == value and value.isprintable()


@dataclass(frozen=True)
class BusinessReading:
    ticker: str
    sec_cik: str
    metric: str
    definition: str
    unit: str
    timing: str
    start: str
    end: str
    amount: str
    published: str
    excerpt: str
    source: str
    saved_at: str

    def __post_init__(self):
        start, end, published = map(_iso_date, (self.start, self.end, self.published))
        saved = _utc_timestamp(self.saved_at)
        minimum, maximum = _PERIOD_DAYS["quarterly"]
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not _text(self.metric, 80) or not _text(self.definition, 240) or not _text(self.excerpt, 360)
                or self.unit not in UNITS or self.timing not in TIMINGS
                or not start or not end or not published or not saved or not end <= published <= saved.date()
                or not minimum <= (end - start).days <= maximum):
            raise ValueError(_BAD)
        pattern = r"[0-9]{1,16}" if self.unit == "Count" else r"[+-]?[0-9]{1,16}(?:\.[0-9]{1,6})?"
        if not isinstance(self.amount, str) or not re.fullmatch(pattern, self.amount):
            raise ValueError(_BAD)
        url = urlsplit(_source(self.source, self))
        if ("?" in self.source or "#" in self.source or url.path in ("", "/")
                or url.hostname.endswith((".local", ".internal", ".localhost"))):
            raise ValueError(_BAD)

    @property
    def identity(self):
        return self.ticker, self.sec_cik

    @property
    def series(self):
        return self.metric, self.definition, self.unit, self.timing


def _validate(rows):
    """A corrected basis supersedes the prior reading for the same issuer, metric and quarter."""
    latest = {}
    for row in rows:
        key = row.identity, row.metric, row.end
        previous = latest.get(key)
        if previous and (previous.start != row.start or previous.published > row.published):
            raise ValueError(_BAD)
        if previous and replace(previous, saved_at=row.saved_at, amount=row.amount) == row and (
                Decimal(previous.amount) == Decimal(row.amount)):
            raise ValueError(_BAD)
        latest[key] = row


def _read(fd):
    rows, revision = read_history(fd, _FILE, _SCHEMA, BusinessReading, _now())
    _validate(rows)
    return rows, revision


def load_readings(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def save_reading(root, draft, *, profile_revision, revision):
    if not positions_enabled("local") or type(draft) is not BusinessReading:
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        rows, actual = _read(fd)
        now = _now()
        if (profile.unmatched or not profile.confirmed or profile.revision != profile_revision or actual != revision
                or draft.identity not in {p.identity for p in profile.positions}
                or (rows and _utc_timestamp(rows[-1].saved_at) >= now)
                or _utc_timestamp(draft.saved_at).date() != now.date()):
            raise ValueError(_BAD)
        record = replace(draft, saved_at=now.isoformat())
        updated = (*rows, record)
        _validate(updated)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[0] != updated:
            raise ValueError(_BAD)
        return record
