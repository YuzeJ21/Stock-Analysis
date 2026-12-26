"""Local, owner-transcribed earnings dates, independent of filed results and estimates."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import os
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import _source
from src.holdings_profile import _profile, positions_enabled
from src.online_filing_context import _latest
from src.personal_refresh_store import _file_revision
from src.personal_research_list import _json, _list_directory, _publish_private_file, _read_list
from src.sec_association_receipt import _json_object
from src.sec_research_review import _ticker
from src.verified_workbench_evidence import accession_counts


_FILE = "local.earnings-announcements.json"
_SCHEMA = "earnings-announcements-v1"
_LIMIT = 1024 * 1024
_BAD = "Cannot verify private earnings dates"
SESSIONS = ("Time not specified", "Before open", "During trading", "After close")
_MARKET = ZoneInfo("America/New_York")


def _now():
    return datetime.now(timezone.utc)


def _market_day(stamp):
    return stamp.astimezone(_MARKET).date()


@dataclass(frozen=True)
class Announcement:
    ticker: str
    sec_cik: str
    period: str
    report: str
    session: str
    announced: str
    source: str
    recorded: str

    def __post_init__(self):
        period, report, announced = map(_iso_date, (self.period, self.report, self.announced))
        saved = _utc_timestamp(self.recorded)
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik) or not period or not report or not announced
                or not saved or not announced <= _market_day(saved) <= report or period >= report
                or self.session not in SESSIONS):
            raise ValueError(_BAD)
        # Do not save private query strings or fragments from copied announcement URLs.
        url = urlsplit(_source(self.source, self))
        if ("?" in self.source or "#" in self.source or url.path in ("", "/")
                or url.hostname.endswith((".local", ".internal", ".localhost"))):
            raise ValueError(_BAD)


def _read(fd):
    revision = _file_revision(fd, _FILE, _LIMIT)
    if revision is None:
        return {}, None
    with os.fdopen(os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
            raise ValueError(_BAD)
        raw = stream.read(_LIMIT + 1)
    packet = _json_object(raw, _BAD)
    if (len(raw) != info.st_size or packet.pop("sha256", None) != sha256(_json(packet)).hexdigest()
            or set(packet) != {"schema", "dates"} or packet["schema"] != _SCHEMA
            or not isinstance(packet["dates"], list)):
        raise ValueError(_BAD)
    records = {}
    now = _now()
    try:
        for data in packet["dates"]:
            row = Announcement(**data)
            key = row.ticker, row.sec_cik
            if key in records or _utc_timestamp(row.recorded) > now:
                raise ValueError(_BAD)
            records[key] = row
    except (TypeError, OverflowError, AttributeError) as exc:
        raise ValueError(_BAD) from exc
    return records, revision


def announcements(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return {}, None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def _save(root, position_revision, revision, key, entry):
    """Only the selected holding changes. Preserve dormant entries for other identities."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        sheet = _profile(fd, _read_list(fd, "local"))
        rows, actual = _read(fd)
        if (sheet.unmatched or sheet.revision != position_revision or revision != actual
                or key not in {p.identity for p in sheet.positions}):
            raise ValueError(_BAD)
        if entry is None:
            if key not in rows:
                raise ValueError(_BAD)
            del rows[key]
        else:
            now = _now()
            if (not isinstance(entry, Announcement) or (entry.ticker, entry.sec_cik) != key
                    or _utc_timestamp(entry.recorded) > now or _iso_date(entry.report) < _market_day(now)):
                raise ValueError(_BAD)
            rows[key] = entry
        packet = dict(schema=_SCHEMA, dates=[asdict(e) for e in rows.values()])
        raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n"
        if len(raw) > _LIMIT:
            raise ValueError(_BAD)
        _publish_private_file(fd, _FILE, raw)


def _period_filing(event, inventory):
    """Match a period end in a verified inventory. An 8-K report date is not a fiscal period."""
    if not event or not inventory:
        return "", None
    rows = [r for period in inventory["periods"].values() for r in period]
    matches = [r for r in rows if r["period_end"] == event.period]
    if any(g["period_end"] == event.period for g in inventory.get("metadata_gaps", ())):
        return "Check filing versions", None
    if not matches:
        return ("Later period on file" if any(r["period_end"] > event.period for r in rows) else ""), None
    latest = _latest(matches)
    counts = accession_counts(inventory)
    if (not latest or any(counts[r["accession"]] != 1 for r in matches)
            or len({r["form"].removesuffix("/A") for r in matches}) != 1
            or sum(not r["amendment"] for r in matches) > 1
            or (len(matches) > 1 and not latest["amendment"])):
        return "Check filing versions", None
    return ("Review amendment" if latest["amendment"] else "Period already filed"), latest


def _status(event, today, inventory):
    if not event:
        return "No date entered"
    status, _ = _period_filing(event, inventory)
    if status:
        return status
    if event.report < today.isoformat():
        return "Past date"
    return "Today" if event.report == today.isoformat() else "Upcoming"
