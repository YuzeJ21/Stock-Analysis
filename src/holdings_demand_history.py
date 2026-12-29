"""Owner-entered demand scenarios. Keep references to evidence without copying holdings or quotes."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import re

from src import holdings_hurdle_store as hurdles, holdings_portfolio_tests as journal
from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_event_demand import Demand
from src.holdings_filing_valuation import _plans
from src.holdings_portfolio_valuation import _numbers
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.holdings_sessions import close_time, trading_day
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import MAX_TRACKED_ISSUERS, _json, _list_directory, _read_list
from src.sec_research_review import _ticker

_FILE = "local.demand-scenarios.json"
_SCHEMA = "demand-scenarios-v1"
_BAD = "Cannot verify saved demand assumptions"


def _now():
    return datetime.now(timezone.utc)


def _valid_ref(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def quote_ref(price):
    return sha256(_json(_numbers(price)[0].as_integer_ratio())).hexdigest()


def evidence(change, report):
    subject = change.current
    basis = (report.period.end, report.period.accession, report.accepted_at.isoformat(),
             sorted((key, value.as_integer_ratio()) for key, value in getattr(report, "figures", {}).items()),
             sorted(getattr(report, "conflicts", ())), subject["period_end"], subject["filing_ref"],
             _numbers(subject["eps"])[0].as_integer_ratio(), str(change.end), change.remaining)
    return sha256(_json(basis)).hexdigest()


@dataclass(frozen=True)
class Exposure:
    ticker: str
    sec_cik: str
    exposed: float
    flow: float
    margin: float | None
    spending: float | None
    plan: str
    filing: str
    accepted: str
    quote: str

    @property
    def identity(self):
        return self.ticker, self.sec_cik

    def __post_init__(self):
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not all(_valid_ref(v) for v in (self.plan, self.filing, self.quote))
                or not _utc_timestamp(self.accepted)):
            raise ValueError(_BAD)
        if self.margin is not None or self.spending is not None:
            _numbers(self.margin, self.spending)
            if self.spending < 0:
                raise ValueError(_BAD)


@dataclass(frozen=True)
class Scenario:
    event: str
    close: str
    demand: float
    items: tuple[Exposure, ...]
    saved_at: str

    def __post_init__(self):
        day, stamp = _iso_date(self.close), _utc_timestamp(self.saved_at)
        if (not _valid_ref(self.event) or not day or not trading_day(day) or not stamp or close_time(day) > stamp
                or type(self.items) is not tuple or not 1 <= len(self.items) <= MAX_TRACKED_ISSUERS
                or len({i.sec_cik for i in self.items}) != len(self.items)
                or len({i.ticker for i in self.items}) != len(self.items)):
            raise ValueError(_BAD)
        for item in self.items:
            if (_utc_timestamp(item.accepted) >= close_time(day)
                    or self.shock(item).change == -100 and item.exposed == 100):
                raise ValueError(_BAD)

    def shock(self, item):
        return Demand(self.demand, item.exposed, item.flow)

    def matches(self, plan):
        return (not isinstance(plan, journal.Investigation) and journal.reference(plan) == self.event
                and _utc_timestamp(plan.saved_at) <= _utc_timestamp(self.saved_at)
                and all(item.identity in plan.identities for item in self.items))


@dataclass(frozen=True)
class Reassessment(Scenario):
    parent: str

    def __post_init__(self):
        super().__post_init__()
        if not _valid_ref(self.parent):
            raise ValueError(_BAD)

    def check(self, earlier):
        if (not earlier or self.event != earlier.event or self.close < earlier.close
                or self.demand != earlier.demand or _utc_timestamp(self.saved_at) <= _utc_timestamp(earlier.saved_at)):
            raise ValueError(_BAD)
        original = {line.identity: line for line in earlier.items}
        changed = False
        for line in self.items:
            source = original.get(line.identity)
            if (not source or _utc_timestamp(source.accepted) > _utc_timestamp(line.accepted)
                    or (line.exposed, line.flow, line.margin, line.spending)
                    != (source.exposed, source.flow, source.margin, source.spending)):
                raise ValueError(_BAD)
            changed |= (source.plan, source.filing) != (line.plan, line.filing)
        if not changed:
            raise ValueError(_BAD)


def _schema(rows):
    return "demand-scenarios-v2" if any(isinstance(r, Reassessment) for r in rows) else _SCHEMA


def _decode(**fields):
    if not isinstance(fields.get("items"), list):
        raise ValueError(_BAD)
    kind = Reassessment if "parent" in fields else Scenario
    return kind(**dict(fields, items=tuple(Exposure(**row) for row in fields["items"])))


def _read(fd, now):
    rows, revision = read_history(fd, _FILE, _schema, _decode, now)
    previous = {}
    for row in rows:
        if isinstance(row, Reassessment):
            row.check(previous.get(row.parent))
        previous[journal.reference(row)] = row
    return rows, revision


def load(root, now):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, now)


def draft(plan, close, inputs, available, companies, now):
    changes, cash = inputs
    items = []
    for key, shock in changes.items():
        change, report = available[key][0], companies[key].latest
        if change.plan.identity != key or report.identity != key or change.current["price_date"] != close:
            raise ValueError(_BAD)
        items.append(Exposure(*key, shock.exposed, shock.flow, *cash.get(key[0], (None, None)),
                              journal.reference(change.plan), evidence(change, report),
                              report.accepted_at.isoformat(), quote_ref(change.current["price"])))
    demand, = {s.change for s in changes.values()}
    return Scenario(journal.reference(plan), close, demand, tuple(items), now.isoformat())


def save(root, item, profile_revision, monitor, revision):
    if not positions_enabled("local") or type(item) not in (Scenario, Reassessment):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        stamp = _now()
        sheet = _profile(fd, _read_list(fd, "local"))
        rows, current = _read(fd, stamp)
        plans = journal.read_tests(fd, sheet, stamp)[0]
        if (sheet.revision != profile_revision or revision != current or monitor_cache_revision(fd, "local") != monitor
                or item.event not in plans or not item.matches(plans[item.event])
                or _utc_timestamp(item.saved_at) > stamp or rows and _utc_timestamp(rows[-1].saved_at) >= stamp
                or any(replace(row, saved_at=item.saved_at) == item for row in rows)):
            raise ValueError(_BAD)
        review = isinstance(item, Reassessment)
        if review:
            item.check(next((r for r in rows if journal.reference(r) == item.parent), None))
        records, _ = hurdles._read(fd)
        for line in item.items:
            before, later = _plans(records, line.identity, _utc_timestamp(line.accepted), stamp)
            chosen = later[-1] if review and later else before
            if not chosen or not chosen.operating or journal.reference(chosen) != line.plan:
                raise ValueError(_BAD)
        updated = (*rows, replace(item, saved_at=stamp.isoformat()))
        publish_history(fd, _FILE, _schema(updated), updated)
        if _read(fd, stamp)[0] != updated:
            raise ValueError(_BAD)
        return updated[-1]
