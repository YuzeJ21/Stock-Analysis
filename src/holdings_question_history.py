"""Owner-selected portfolio questions and immutable snapshots of their checked outcomes."""
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import re

from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.holdings_release_claims import QUARTER_OVER_QUARTER, YEAR_OVER_YEAR
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import MAX_TRACKED_ISSUERS, _list_directory, _read_list
from src.sec_research_review import _ticker

_FILE = "local.followed-questions.json"
_SCHEMA = "followed-questions-v1"
_BAD = "Cannot verify followed business questions"


def _now():
    return datetime.now(timezone.utc)


def canonical(parsed):
    """Store only the normalized tests, never the owner's original words."""
    from src.holdings_business_question import parse

    if not parsed:
        raise ValueError(_BAD)
    parts, window = parsed
    if window not in (YEAR_OVER_YEAR, QUARTER_OVER_QUARTER):
        raise ValueError(_BAD)
    tests = " and ".join(subject + (" rise" if up else " fall") for subject, up in parts)
    question = f"Did {tests} {'YoY' if window == YEAR_OVER_YEAR else 'QoQ'}?"
    if parse(question) != parsed:
        raise ValueError(_BAD)
    return question


@dataclass(frozen=True)
class Result:
    ticker: str
    sec_cik: str
    status: str
    end: str
    evidence: str

    def __post_init__(self):
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or self.status not in ("Matches", "Counterexample", "Unknown")
                or not _iso_date(self.end) and (self.end != "" or self.status != "Unknown")
                or not isinstance(self.evidence, str) or not re.fullmatch("[0-9a-f]{64}", self.evidence)):
            raise ValueError(_BAD)

    @property
    def identity(self):
        return self.ticker, self.sec_cik


@dataclass(frozen=True)
class Follow:
    question: str
    results: tuple[Result, ...]
    saved_at: str

    def __post_init__(self):
        from src.holdings_business_question import parse

        stamp = _utc_timestamp(self.saved_at)
        if (not stamp or not isinstance(self.question, str) or canonical(parse(self.question)) != self.question
                or type(self.results) is not tuple or len(self.results) > MAX_TRACKED_ISSUERS
                or any(type(row) is not Result or row.end and _iso_date(row.end) > stamp.date() for row in self.results)
                or len({r.sec_cik for r in self.results}) != len(self.results)
                or len({r.ticker.replace(".", "-") for r in self.results}) != len(self.results)):
            raise ValueError(_BAD)


def _decode(question, results, saved_at):
    if not isinstance(results, list):
        raise ValueError(_BAD)
    return Follow(question, tuple(Result(**row) for row in results), saved_at)


def _current(rows):
    current = {}
    for row in rows:
        previous = current.get(row.question)
        if not row.results:
            if not previous:
                raise ValueError(_BAD)
            del current[row.question]
        else:
            if previous and set(previous.results) == set(row.results):
                raise ValueError(_BAD)
            current[row.question] = row
    return current


def _read(fd):
    return read_history(fd, _FILE, _SCHEMA, _decode, _now())


def history(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        rows, revision = _read(fd)
        _current(rows)
        return rows, revision


def active(root):
    rows, revision = history(root)
    return _current(rows), revision


def save(root, sheet, revision, cache, question, results):
    """Append a baseline or explicit stop only while the displayed inputs still match."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        rows, current = _read(fd)
        if (not profile.confirmed or profile.unmatched or profile.revision != sheet or revision != current
                or monitor_cache_revision(fd, "local") != cache):
            raise ValueError(_BAD)
        now = _now()
        item = Follow(question, results, now.isoformat())
        if (rows and _utc_timestamp(rows[-1].saved_at) >= now
                or results and {r.identity for r in results} != {p.identity for p in profile.positions}):
            raise ValueError(_BAD)
        updated = (*rows, item)
        _current(updated)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[0] != updated:
            raise ValueError(_BAD)
