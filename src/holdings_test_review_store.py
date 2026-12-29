"""Independent owner reviews of passages, KPI readings and original filing pairs."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import fcntl
from hashlib import sha256
import re
from typing import TYPE_CHECKING

from src import holdings_hypothesis_store as hypotheses
from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_events import _market_day
from src.holdings_explanation_search import later_test_matches
from src.holdings_kpi_review import CheckedThreshold, preferences_current
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import _json, _list_directory, _read_list
from src.sec_research_review import _ticker

if TYPE_CHECKING:
    from src.holdings_watchlist_fit import WatchlistResearch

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
class DatedReview(LeadReview):
    accepted_at: str
    reading: str

    def _valid_time(self, hypothesis, saved):
        accepted = _utc_timestamp(self.accepted_at)
        return (accepted and hypothesis < accepted <= saved and isinstance(self.reading, str)
                and 1 <= len(self.reading) <= 1024 and self.reading.isprintable())


@dataclass(frozen=True)
class FilingReview(DatedReview):
    next_test: str

    def _valid_time(self, hypothesis, saved):
        return super()._valid_time(hypothesis, saved) and (self.next_test == "" or hypotheses._text(self.next_test))

    @property
    def follow_up(self):
        return f"\nNext test · {self.next_test}" if self.next_test else ""


@dataclass(frozen=True)
class ScheduledFilingReview(FilingReview):
    """Keep undated reviews byte-compatible with the references in existing forecasts."""
    review_by: str

    def _valid_time(self, hypothesis, saved):
        day = _iso_date(self.review_by)
        return super()._valid_time(hypothesis, saved) and self.next_test and day and day >= _market_day(saved)

    @property
    def follow_up(self):
        return super().follow_up + f" · Review date {self.review_by} ET"


def _filing_schema(rows):
    if any(isinstance(row, ScheduledFilingReview) for row in rows):
        return "business-filing-reviews-v2"
    return "business-filing-reviews-v1"


def _filing_record(**fields):
    kind = ScheduledFilingReview if "review_by" in fields else FilingReview
    return kind(**fields)


_PASSAGES = _FILE, _SCHEMA, LeadReview
_KPIS = _KPI_FILE, _KPI_SCHEMA, DatedReview
_FILINGS = "local.business-filing-reviews.json", _filing_schema, _filing_record


def filing_digest(row, identity, record):
    """A repeated check can renew the packet without changing either tested observation."""
    test = record.link_test
    period, accepted = record.statement
    if (identity not in row.group[2] or not test or test.direction != "Same direction"
            or test.sources[-1] != (period.end, period.source_url)):
        raise ValueError(_BAD)
    scope = (asdict(row), identity, period.accession, accepted.isoformat(), test.sources, test.subject,
             test.expected_up, test.window, test.revenue_basis, test.before.as_integer_ratio(),
             test.after.as_integer_ratio(), test.starts, test.prior_accepted_at)
    return sha256(_json(scope)).hexdigest()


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


def _read(fd, history, series):
    name, schema, kind = series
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
    return _load(root, _KPIS if kpi else _PASSAGES)


def load_filing_reviews(root):
    return _load(root, _FILINGS)


def filing_reference(review, hypothesis):
    """Bind an explicit forecast link to the owner's exact interpretation and original test."""
    return sha256(_json((asdict(review), asdict(hypothesis)))).hexdigest()


def filing_review_index(root):
    """Resolve historical links independently of the latest interpretation and current price."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return {}
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _filing_index(fd)


def _filing_index(fd):
    """Read the original reviews under the caller's private directory lock."""
    rows, _ = hypotheses._read(fd)
    reviews, _ = _read(fd, rows, _FILINGS)
    by_time = {row.saved_at: row for row in rows}
    index = {}
    for review in reviews:
        row = by_time[review.hypothesis_at]
        index[filing_reference(review, row)] = review, row
    return index


def original_filing_review(entry, index):
    pair = index.get(entry.filing_review_ref)
    if pair:
        review, _ = pair
        if (review.identity == (entry.ticker, entry.sec_cik)
                and _utc_timestamp(review.saved_at) <= _utc_timestamp(entry.saved_at)):
            return pair


def _load(root, series):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, hypotheses._read(fd)[0], series)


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
        return DatedReview(row.saved_at, *hit.identity, evidence_sha256, interpretation, now.isoformat(),
                           hit.accepted.isoformat(), hit.detail)

    return _save(root, row, hit.identity, record, profile_revision, history_revision, revision, series=_KPIS)


def _replay_filing(root, fd, now, issuer, row, displayed, monitor_revision):
    from src.holdings_dashboard import FILING_MAX_AGE
    from src.holdings_fundamentals import _inventory, quarter_sources
    from src.holdings_thesis_filings import linked_filed_test

    identity = issuer.ticker, issuer.sec_cik
    if monitor_cache_revision(fd, "local") != monitor_revision:
        raise ValueError(_BAD)
    snapshots = list_research_contexts(profile_key="local", ticker=issuer.ticker, sec_cik=issuer.sec_cik,
                                       project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
    if not snapshots or tuple(snapshots) != displayed.saves:
        raise ValueError(_BAD)
    checked = _inventory(issuer, displayed.inventory, now)
    period, accepted = displayed.statement
    observed = _utc_timestamp(checked["observed_at"]) if checked else None
    anchor = checked["latest"]["quarterly"] if checked else None
    if (not observed or not accepted <= observed <= now or now - observed > FILING_MAX_AGE
            or not anchor or anchor["accession"] != period.accession
            or _utc_timestamp(anchor["accepted_at"]) != accepted):
        raise ValueError(_BAD)
    source = quarter_sources({identity: snapshots[0]}, {identity: snapshots})[identity]
    test = linked_filed_test(issuer, row, source, checked, now)
    if not test or test != displayed.link_test:
        raise ValueError(_BAD)
    return test


@dataclass(frozen=True)
class DraftFilingReview:
    """For this render only. Neither the interpretation nor the test is copied into the estimate."""
    review: FilingReview
    hypothesis: hypotheses.Hypothesis
    displayed: "WatchlistResearch"
    profile_revision: str
    monitor_revision: tuple | None

    @property
    def reference(self):
        return filing_reference(self.review, self.hypothesis)

    def verify(self, root, fd, now, sheet, issuer, start):
        key = issuer.ticker, issuer.sec_cik
        row = self.hypothesis
        history, _ = hypotheses._read(fd)
        latest = next((item for item in reversed(history) if item.group == row.group), None)
        reviews, _ = _read(fd, history, _FILINGS)
        if (not sheet.confirmed or sheet.revision != self.profile_revision or latest != row
                or latest_test_review(reviews, row, key) != self.review
                or self.review.evidence_sha256 != filing_digest(row, key, self.displayed)
                or self.displayed.statement[0].end >= start):
            raise ValueError(_BAD)
        _replay_filing(root, fd, now, issuer, row, self.displayed, self.monitor_revision)


def save_filing_review(root, row, issuer, displayed, interpretation, next_test, *, evidence_sha256,
                       profile_revision, history_revision, revision, monitor_revision, review_by=None):
    """Rebuild the comparison from local evidence under the same lock as the private review."""
    identity = issuer.ticker, issuer.sec_cik
    if filing_digest(row, identity, displayed) != evidence_sha256:
        raise ValueError(_BAD)

    def record(fd, now):
        test = _replay_filing(root, fd, now, issuer, row, displayed, monitor_revision)
        accepted = displayed.statement[1]
        reading = (f"{test.intervals} · {test.result} · SEC acceptance "
                   f"{test.prior_accepted_at} → {accepted.isoformat()}")
        fields = (row.saved_at, *identity, evidence_sha256, interpretation, now.isoformat(),
                  accepted.isoformat(), reading, next_test)
        if review_by is not None:
            return ScheduledFilingReview(*fields, review_by)
        return FilingReview(*fields)

    return _save(root, row, identity, record, profile_revision, history_revision, revision, series=_FILINGS)


def save_test_review(root, row, identity, interpretation, *, summaries, today, evidence_sha256,
                     profile_revision, history_revision, revision):
    """Recompute the displayed match from this rerun's summaries before appending a private review."""
    def record(fd, now):
        if today != now.date() or review_digest(row, identity, summaries, today) != evidence_sha256:
            raise ValueError(_BAD)
        return LeadReview(row.saved_at, *identity, evidence_sha256, interpretation, now.isoformat())

    return _save(root, row, identity, record, profile_revision, history_revision, revision, series=_PASSAGES)


def _save(root, row, identity, build, profile_revision, history_revision, revision, *, series):
    if (not positions_enabled("local") or type(row) is not hypotheses.Hypothesis
            or type(identity) is not tuple or identity not in row.group[2]):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        history, current_revision = hypotheses._read(fd)
        rows, actual = _read(fd, history, series)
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
        name, schema, _ = series
        publish_history(fd, name, schema(updated) if callable(schema) else schema, updated)
        if _read(fd, history, series)[0] != updated:
            raise ValueError(_BAD)
        return record
