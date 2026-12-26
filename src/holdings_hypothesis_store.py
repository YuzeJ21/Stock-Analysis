"""Owner-reviewed business links. Positions, prices and scenario moves stay out of this history."""
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import re

from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.personal_research_list import MAX_TRACKED_ISSUERS, _list_directory, _read_list
from src.sec_research_review import _ticker


_FILE = "local.business-hypotheses.json"
_SCHEMA = "business-hypotheses-v1"
_BAD = "Cannot verify private business hypotheses"


def _now():
    return datetime.now(timezone.utc)


def _text(value):
    return isinstance(value, str) and 1 <= len(value) <= 240 and value == value.strip() and value.isprintable()


@dataclass(frozen=True)
class HypothesisLink:
    ticker: str
    sec_cik: str
    role: str
    test: str
    evidence_sha256: str

    def __post_init__(self):
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not _text(self.role) or not _text(self.test)
                or not isinstance(self.evidence_sha256, str) or not re.fullmatch("[0-9a-f]{64}", self.evidence_sha256)):
            raise ValueError(_BAD)

    @property
    def identity(self):
        return self.ticker, self.sec_cik


@dataclass(frozen=True)
class Hypothesis:
    question: str
    event: str
    links: tuple[HypothesisLink, ...]
    saved_at: str

    def __post_init__(self):
        links = self.links
        if (not _text(self.question) or not _text(self.event) or not _utc_timestamp(self.saved_at)
                or type(links) is not tuple or not 2 <= len(links) <= MAX_TRACKED_ISSUERS
                or any(type(link) is not HypothesisLink for link in links)
                or len({link.sec_cik for link in links}) != len(links)
                or len({link.ticker.replace(".", "-") for link in links}) != len(links)
                or tuple(sorted(links, key=lambda link: link.identity)) != links):
            raise ValueError(_BAD)

    @property
    def content(self):
        return self.question, self.event, self.links

    @property
    def group(self):
        return self.question, self.event, tuple(link.identity for link in self.links)


def _record(*, question, event, links, saved_at):
    if not isinstance(links, list) or not 2 <= len(links) <= MAX_TRACKED_ISSUERS:
        raise ValueError(_BAD)
    return Hypothesis(question, event, tuple(HypothesisLink(**link) for link in links), saved_at)


def _read(fd):
    rows, revision = read_history(fd, _FILE, _SCHEMA, _record, _now())
    latest = {}
    for row in rows:
        if latest.get(row.group) == row.links:
            raise ValueError(_BAD)
        latest[row.group] = row.links
    return rows, revision


def load_hypotheses(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def save_hypothesis(root, question, event, links, *, profile_revision, revision):
    if (not positions_enabled("local") or type(links) is not tuple or not 2 <= len(links) <= MAX_TRACKED_ISSUERS
            or any(type(link) is not HypothesisLink for link in links)):
        raise ValueError(_BAD)
    ordered = tuple(sorted(links, key=lambda link: link.identity))
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        rows, actual = _read(fd)
        now = _now()
        record = Hypothesis(question, event, ordered, now.isoformat())
        held = {position.identity for position in profile.positions}
        if (profile.unmatched or not profile.confirmed or profile.revision != profile_revision or actual != revision
                or any(link.identity not in held for link in ordered)
                or (rows and _utc_timestamp(rows[-1].saved_at) >= now)
                or next((r.links for r in reversed(rows) if r.group == record.group), None) == record.links):
            raise ValueError(_BAD)
        updated = (*rows, record)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[0] != updated:
            raise ValueError(_BAD)
        return record
