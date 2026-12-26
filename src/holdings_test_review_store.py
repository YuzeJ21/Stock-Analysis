"""Owner interpretations of later disproof wording, independent of hypothesis approval."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import fcntl
from hashlib import sha256
import re

from src import holdings_hypothesis_store as hypotheses
from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_explanation_search import later_test_matches
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.personal_research_list import _json, _list_directory, _read_list
from src.sec_research_review import _ticker


_FILE = "local.business-test-reviews.json"
_SCHEMA = "business-test-reviews-v1"
_BAD = "Cannot verify private test reviews"


def _now():
    return datetime.now(timezone.utc)


def review_digest(row, identity, summaries, today):
    """Bind every distinctive match for this link, irrespective of display order or unrelated notes."""
    if (type(row) is not hypotheses.Hypothesis or type(today) is not date
            or identity not in tuple(link.identity for link in row.links)):
        return None
    summary = summaries.get(identity)
    if not summary:
        return None
    matches = later_test_matches(row, {identity: summary}, today).get(identity)
    if not matches:
        return None
    passages = sorted((day.isoformat(), text, url, words) for (day, text, url), words in matches)
    scope = (asdict(row), identity, summary["end"].isoformat(), summary["released"].isoformat(),
             summary["accession"], summary["status"], passages)
    return sha256(_json(scope)).hexdigest()


@dataclass(frozen=True)
class LeadReview:
    hypothesis_at: str
    ticker: str
    sec_cik: str
    evidence_sha256: str
    interpretation: str
    saved_at: str

    def __post_init__(self):
        hypothesis, saved = _utc_timestamp(self.hypothesis_at), _utc_timestamp(self.saved_at)
        if (not hypothesis or not saved or hypothesis.date() >= saved.date()
                or not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not isinstance(self.evidence_sha256, str) or not re.fullmatch("[0-9a-f]{64}", self.evidence_sha256)
                or not hypotheses._text(self.interpretation)):
            raise ValueError(_BAD)

    @property
    def identity(self):
        return self.ticker, self.sec_cik


def latest_test_review(rows, row, identity):
    """A reversion after a correction needs a new review, even for previously seen wording."""
    return next((r for r in reversed(rows) if r.hypothesis_at == row.saved_at and r.identity == identity), None)


def _read(fd, history):
    rows, revision = read_history(fd, _FILE, _SCHEMA, LeadReview, _now())
    links = {row.saved_at: {link.identity for link in row.links} for row in history}
    latest = {}
    for review in rows:
        key = review.hypothesis_at, review.identity
        if (review.identity not in links.get(review.hypothesis_at, ())
                or latest.get(key) == review.evidence_sha256):
            raise ValueError(_BAD)
        latest[key] = review.evidence_sha256
    return rows, revision


def load_test_reviews(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, hypotheses._read(fd)[0])


def _group(row):
    return row.question, row.event, tuple(link.identity for link in row.links)


def save_test_review(root, row, identity, interpretation, *, summaries, today, evidence_sha256,
                     profile_revision, history_revision, revision):
    """Recompute the displayed match from this rerun's summaries before appending a private review."""
    if (not positions_enabled("local") or type(row) is not hypotheses.Hypothesis
            or type(identity) is not tuple or identity not in _group(row)[2]):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        history, current_revision = hypotheses._read(fd)
        rows, actual = _read(fd, history)
        now = _now()
        group = _group(row)
        current = next((item for item in reversed(history) if _group(item) == group), None)
        previous = latest_test_review(rows, row, identity)
        held = {p.identity for p in profile.positions}
        record = LeadReview(row.saved_at, *identity, evidence_sha256, interpretation, now.isoformat())
        if (profile.unmatched or not profile.confirmed or profile.revision != profile_revision
                or not held.issuperset(group[2]) or current_revision != history_revision or current != row
                or actual != revision or (rows and _utc_timestamp(rows[-1].saved_at) >= now)
                or (previous and previous.evidence_sha256 == evidence_sha256) or today != now.date()
                or review_digest(row, identity, summaries, today) != evidence_sha256):
            raise ValueError(_BAD)
        updated = (*rows, record)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd, history)[0] != updated:
            raise ValueError(_BAD)
        return record
