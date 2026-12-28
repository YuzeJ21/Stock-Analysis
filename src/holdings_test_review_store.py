"""Private interpretations of later passages and KPI readings, separate from hypothesis approval."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import fcntl
from hashlib import sha256
import re

from src import holdings_hypothesis_store as hypotheses
from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_explanation_search import later_test_matches
from src.holdings_kpi_review import CheckedThreshold, preferences_current
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import _json, _list_directory, _read_list
from src.sec_research_review import _ticker


_FILE = "local.business-test-reviews.json"
_SCHEMA = "business-test-reviews-v1"
_KPI_FILE = "local.business-kpi-reviews.json"
_KPI_SCHEMA = "business-kpi-reviews-v1"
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
        if (not hypothesis or not saved or not self._valid_time(hypothesis, saved)
                or not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not isinstance(self.evidence_sha256, str) or not re.fullmatch("[0-9a-f]{64}", self.evidence_sha256)
                or not hypotheses._text(self.interpretation)):
            raise ValueError(_BAD)

    def _valid_time(self, hypothesis, saved):
        return hypothesis.date() < saved.date()

    @property
    def identity(self):
        return self.ticker, self.sec_cik


@dataclass(frozen=True)
class KpiReview(LeadReview):
    accepted_at: str
    reading: str

    def _valid_time(self, hypothesis, saved):
        accepted = _utc_timestamp(self.accepted_at)
        return (accepted and hypothesis < accepted <= saved and isinstance(self.reading, str)
                and 1 <= len(self.reading) <= 1024 and self.reading.isprintable())


def kpi_digest(row, hit):
    """Ignore repeated checks of the same inputs. Preserve the precise owner test and filing."""
    if (type(hit) is not CheckedThreshold or type(row) is not hypotheses.Hypothesis
            or hit.identity not in row.group[2] or hit.accepted <= _utc_timestamp(row.saved_at)
            or not isinstance(hit.basis_digest, str) or not re.fullmatch("[0-9a-f]{64}", hit.basis_digest)):
        raise ValueError(_BAD)
    scope = asdict(row), hit.identity, hit.accepted.isoformat(), hit.source, hit.prior, hit.basis_digest
    return sha256(_json(scope)).hexdigest()


def latest_test_review(rows, row, identity):
    """A reversion after a correction needs a new review, even for previously seen wording."""
    return next((r for r in reversed(rows) if r.hypothesis_at == row.saved_at and r.identity == identity), None)


def _read(fd, history, *, kpi=False):
    name, schema, kind = (_KPI_FILE, _KPI_SCHEMA, KpiReview) if kpi else (_FILE, _SCHEMA, LeadReview)
    rows, revision = read_history(fd, name, schema, kind, _now())
    links = {row.saved_at: {link.identity for link in row.links} for row in history}
    latest = {}
    for review in rows:
        key = review.hypothesis_at, review.identity
        if (review.identity not in links.get(review.hypothesis_at, ())
                or latest.get(key) == review.evidence_sha256):
            raise ValueError(_BAD)
        latest[key] = review.evidence_sha256
    return rows, revision


def load_test_reviews(root, *, kpi=False):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, hypotheses._read(fd)[0], kpi=kpi)


def kpi_evidence_current(root, fd, reading, now, monitor_revision):
    """Check all local inputs under the writer's lock, including retained conflicting observations."""
    from src.holdings_dashboard import FILING_MAX_AGE

    if (not preferences_current(fd, reading.preference_revision) or monitor_cache_revision(fd, "local") != monitor_revision
            or not reading.accepted <= reading.checked_at <= now or now - reading.checked_at > FILING_MAX_AGE):
        return False
    snapshots = list_research_contexts(profile_key="local", ticker=reading.identity[0], sec_cik=reading.identity[1],
                                       project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
    return tuple(s["snapshot_sha256"] for s in snapshots) == (reading.snapshot_digest, *reading.retained_digests)


def save_kpi_review(root, row, hit, interpretation, *, evidence_sha256, profile_revision, history_revision, revision,
                    monitor_revision):
    if kpi_digest(row, hit) != evidence_sha256:
        raise ValueError(_BAD)

    def record(fd, now):
        if not kpi_evidence_current(root, fd, hit, now, monitor_revision):
            raise ValueError(_BAD)
        return KpiReview(row.saved_at, *hit.identity, evidence_sha256, interpretation, now.isoformat(),
                         hit.accepted.isoformat(), hit.detail)

    return _save(root, row, hit.identity, record, profile_revision, history_revision, revision, kpi=True)


def save_test_review(root, row, identity, interpretation, *, summaries, today, evidence_sha256,
                     profile_revision, history_revision, revision):
    """Recompute the displayed match from this rerun's summaries before appending a private review."""
    def record(fd, now):
        if today != now.date() or review_digest(row, identity, summaries, today) != evidence_sha256:
            raise ValueError(_BAD)
        return LeadReview(row.saved_at, *identity, evidence_sha256, interpretation, now.isoformat())

    return _save(root, row, identity, record, profile_revision, history_revision, revision, kpi=False)


def _save(root, row, identity, build, profile_revision, history_revision, revision, *, kpi):
    if (not positions_enabled("local") or type(row) is not hypotheses.Hypothesis
            or type(identity) is not tuple or identity not in row.group[2]):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        history, current_revision = hypotheses._read(fd)
        rows, actual = _read(fd, history, kpi=kpi)
        now = _now()
        current = next((item for item in reversed(history) if item.group == row.group), None)
        previous = latest_test_review(rows, row, identity)
        held = {p.identity for p in profile.positions}
        record = build(fd, now)
        if (profile.unmatched or not profile.confirmed or profile.revision != profile_revision
                or not held.issuperset(row.group[2]) or current_revision != history_revision or current != row
                or actual != revision or (rows and _utc_timestamp(rows[-1].saved_at) >= now)
                or (previous and previous.evidence_sha256 == record.evidence_sha256)):
            raise ValueError(_BAD)
        updated = (*rows, record)
        name, schema = (_KPI_FILE, _KPI_SCHEMA) if kpi else (_FILE, _SCHEMA)
        publish_history(fd, name, schema, updated)
        if _read(fd, history, kpi=kpi)[0] != updated:
            raise ValueError(_BAD)
        return record
