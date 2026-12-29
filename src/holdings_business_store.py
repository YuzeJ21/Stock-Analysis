"""Separate private histories for quarterly operating measures and management guidance."""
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
_GUIDANCE_FILE = "local.measure-guidance.json"
_GUIDANCE_SCHEMA = "measure-guidance-v1"
_BAD = "Cannot verify private operating measures"


def _now():
    return datetime.now(timezone.utc)


def _text(value, limit):
    return isinstance(value, str) and 1 <= len(value) <= limit and value.strip() == value and value.isprintable()


@dataclass(frozen=True)
class _Measure:
    ticker: str
    sec_cik: str
    metric: str
    definition: str
    unit: str
    timing: str
    start: str
    end: str

    def _check_source(self):
        start, end, published = map(_iso_date, (self.start, self.end, self.published))
        saved = _utc_timestamp(self.saved_at)
        minimum, maximum = _PERIOD_DAYS["quarterly"]
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not _text(self.metric, 80) or not _text(self.definition, 240) or not _text(self.excerpt, 360)
                or self.unit not in UNITS or self.timing not in TIMINGS
                or not start or not end or not published or not saved or published > saved.date()
                or not minimum <= (end - start).days <= maximum):
            raise ValueError(_BAD)
        url = urlsplit(_source(self.source, self))
        if ("?" in self.source or "#" in self.source or url.path in ("", "/")
                or url.hostname.endswith((".local", ".internal", ".localhost"))):
            raise ValueError(_BAD)
        return published, end

    def _valid_amount(self, value):
        pattern = r"[0-9]{1,16}" if self.unit == "Count" else r"[+-]?[0-9]{1,16}(?:\.[0-9]{1,6})?"
        return isinstance(value, str) and re.fullmatch(pattern, value) is not None

    @property
    def identity(self):
        return self.ticker, self.sec_cik

    @property
    def series(self):
        return self.metric, self.definition, self.unit, self.timing


@dataclass(frozen=True)
class BusinessReading(_Measure):
    amount: str
    published: str
    excerpt: str
    source: str
    saved_at: str

    def __post_init__(self):
        published, end = self._check_source()
        if published < end or not self._valid_amount(self.amount):
            raise ValueError(_BAD)


@dataclass(frozen=True)
class MeasureGuidance(_Measure):
    low: str
    high: str
    withdrawn: bool
    published: str
    excerpt: str
    source: str
    saved_at: str

    def __post_init__(self):
        published, end = self._check_source()
        if published >= end or type(self.withdrawn) is not bool:
            raise ValueError(_BAD)
        if self.withdrawn:
            if (self.low, self.high) != ("", ""):
                raise ValueError(_BAD)
        elif (not self._valid_amount(self.low) or not self._valid_amount(self.high)
              or Decimal(self.low) > Decimal(self.high)):
            raise ValueError(_BAD)

    @property
    def interval(self):
        if self.withdrawn:
            return "Withdrawn"
        return self.low if Decimal(self.low) == Decimal(self.high) else f"{self.low} to {self.high}"


def _validate_guidance(rows):
    latest = {}
    for row in rows:
        key = row.identity, row.metric, row.end
        prior = latest.get(key)
        if row.withdrawn and (not prior or prior.withdrawn):
            raise ValueError(_BAD)
        if prior and (row.start != prior.start or row.series != prior.series or row.published <= prior.published):
            raise ValueError(_BAD)
        latest[key] = row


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


_READINGS = _FILE, _SCHEMA, BusinessReading, _validate
_GUIDANCE = _GUIDANCE_FILE, _GUIDANCE_SCHEMA, MeasureGuidance, _validate_guidance


def _read(fd, history):
    name, schema, kind, validate = history
    rows, revision = read_history(fd, name, schema, kind, _now())
    validate(rows)
    return rows, revision


def load_readings(root):
    return _load(root, _READINGS)


def load_measure_guidance(root):
    return _load(root, _GUIDANCE)


def guidance_under_lock(fd):
    """Read only after the forecast writer has acquired the same directory's exclusive lock."""
    return _read(fd, _GUIDANCE)[0]


def operating_evidence(root, *, directory=None, profile_revision=None):
    """Read targets and corrections together, reusing the caller's lock during confirmation."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    if directory is None:
        with _list_directory(root) as fd:
            if fd is None:
                raise ValueError(_BAD)
            fcntl.flock(fd, fcntl.LOCK_SH)
            return operating_evidence(root, directory=fd, profile_revision=profile_revision)
    profile = _profile(directory, _read_list(directory, "local"))
    if profile.unmatched or not profile.confirmed or (profile_revision is not None and profile.revision != profile_revision):
        raise ValueError(_BAD)
    return _read(directory, _GUIDANCE)[0], _read(directory, _READINGS)[0]


def _load(root, history):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, history)


def save_reading(root, draft, *, profile_revision, revision, guide=None):
    return _save(root, draft, profile_revision, revision, _READINGS, guide=guide)


def save_measure_guidance(root, draft, *, profile_revision, revision):
    return _save(root, draft, profile_revision, revision, _GUIDANCE)


def _save(root, draft, profile_revision, revision, history, *, guide=None):
    name, schema, kind, validate = history
    if not positions_enabled("local") or type(draft) is not kind:
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        rows, actual = _read(fd, history)
        now = _now()
        if (profile.unmatched or not profile.confirmed or profile.revision != profile_revision or actual != revision
                or draft.identity not in {p.identity for p in profile.positions}
                or (rows and _utc_timestamp(rows[-1].saved_at) >= now)
                or _utc_timestamp(draft.saved_at).date() != now.date()):
            raise ValueError(_BAD)
        if guide is not None:
            # Recheck the exact source used to prefill this period after acquiring the writer lock.
            latest = next((r for r in reversed(guidance_under_lock(fd))
                           if r.identity == draft.identity and r.metric == draft.metric and r.end == draft.end), None)
            if (not latest or latest != guide or latest.withdrawn or latest.start != draft.start
                    or _iso_date(draft.end) >= now.date()
                    or any(r.identity == draft.identity and r.metric == draft.metric and r.end == draft.end
                           for r in rows)):
                raise ValueError(_BAD)
        record = replace(draft, saved_at=now.isoformat())
        updated = (*rows, record)
        validate(updated)
        publish_history(fd, name, schema, updated)
        if _read(fd, history)[0] != updated:
            raise ValueError(_BAD)
        return record
