"""Private, prospective owner expectations. No estimate feed, consensus or trading inputs."""

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
import fcntl
import functools
from hashlib import sha256
from itertools import pairwise
import os
import re

from src import holdings_range_confidence as confidence, holdings_review as view
from src.company_operating_metrics import _same_year_interval
from src.company_research_notes import CompanyNotesScope, load_company_notes, valid_notes_cik
from src.company_sec_online_preview import REVENUE_LABELS, _iso_date, _utc_timestamp
from src.holdings_explanation_search import annual_predictions, dollar_direction, sequential_predictions
from src.holdings_forecast_revision import (
    ForecastRevision, render_error_replay, render_overshoots, render_review_examples, scaled_revenue_amount,
    sequential_reasoning, year_ago_challenge, year_ago_reasoning,
)
from src.holdings_fundamentals import (
    QuarterSources, _inventory, _link, _quarter_fields, _source_retained, _without_disputes, latest_snapshot,
)
from src.holdings_measure_guidance import MEASURE_RULES, similar_quarter_length
from src.holdings_profile import _profile, positions_enabled
from src.online_filing_context import same_filing_metadata, validated_filing_inventory
from src.online_research_context_store import _validate_snapshot
from src.personal_refresh_store import _file_revision
from src.personal_research_list import _json, _list_directory, _publish_private_file, _read_list
from src.research_thesis_journal import _parse_timestamp
from src.sec_association_receipt import _json_object
from src.sec_research_review import _ticker
from src.verified_workbench_evidence import FilingPeriod, _PERIOD_DAYS, _verified_periods


_FILE = "local.holding-expectations.json"
_SCHEMA = "holding-expectations-v1"
_WITH_REASONS = "holding-expectations-v2"
_WITH_RANGES = "holding-expectations-v3"
_WITH_LESSONS = "holding-expectations-v4"
_WITH_TESTS = "holding-expectations-v5"
_WITH_OPERATING_TESTS = "holding-expectations-v6"
_WITH_FILING_REVIEWS = "holding-expectations-v7"
_WITH_CONFIDENCE = "holding-expectations-v8"
_USD = re.compile(r"-?[0-9]{1,16}(?:\.[0-9]{1,2})?")
_LIMIT = 1024 * 1024
_BAD = "Cannot verify private expectations"
_INCOME = {"NetIncomeLoss": "Net income", "ProfitLoss": "Profit or loss including noncontrolling interests"}
_BASES = {**_INCOME, "Revenues": "Revenue", **{k: v for k, v in REVENUE_LABELS.items() if k != "SalesRevenueGoodsNet"}}


def _now():
    return datetime.now(timezone.utc)


def _valid_range(low, estimate, high):
    if low == high == "":
        return True
    return (all(isinstance(s, str) and _USD.fullmatch(s) for s in (low, high))
            and Decimal(low) < Decimal(high) and Decimal(low) <= Decimal(estimate) <= Decimal(high))


def _valid_test(when, amount, due, end):
    if when == amount == due == "":
        return True
    return (when in ("Below", "Above") and isinstance(amount, str) and bool(_USD.fullmatch(amount))
            and (due == "" or (_iso_date(due) is not None and _iso_date(due) > end)))


@dataclass(frozen=True)
class Expectation:
    kind = "quarterly"
    currency = "USD"

    ticker: str
    sec_cik: str
    start: str
    end: str
    basis: str
    usd: str
    saved_at: str
    reason: str = ""
    alternative: str = ""
    thesis_ref: str = ""
    low_usd: str = ""
    high_usd: str = ""
    lesson_ref: str = ""
    lesson_change: str = ""
    before_lesson_usd: str = ""
    review_when: str = ""
    review_usd: str = ""
    review_by: str = ""
    measure_ref: str = ""
    measure_rule: str = ""
    filing_review_ref: str = ""
    filing_change: str = ""
    before_review_usd: str = ""
    range_confidence: str = ""

    def __post_init__(self):
        start, end, saved = _iso_date(self.start), _iso_date(self.end), _utc_timestamp(self.saved_at)
        low, high = _PERIOD_DAYS["quarterly"]
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not start or not end or not saved or saved.date() >= end
                or not low <= (end - start).days <= high or self.basis not in _BASES
                or not isinstance(self.usd, str) or not _USD.fullmatch(self.usd)
                or not _valid_range(self.low_usd, self.usd, self.high_usd)
                or not confidence.valid(self.range_confidence, self.low_usd)
                or not _valid_test(self.review_when, self.review_usd, self.review_by, end)):
            raise ValueError(_BAD)
        for text in (self.reason, self.alternative, self.lesson_change, self.filing_change):
            if not isinstance(text, str) or len(text) > 320 or text.strip() != text or not text.isprintable():
                raise ValueError(_BAD)
        for ref in (self.thesis_ref, self.lesson_ref, self.measure_ref, self.filing_review_ref):
            if not isinstance(ref, str) or not re.fullmatch(r"(?:[0-9a-f]{64})?", ref):
                raise ValueError(_BAD)
        if self.measure_ref:
            if not self.reason or self.measure_rule not in MEASURE_RULES:
                raise ValueError(_BAD)
        elif self.measure_rule != "":
            raise ValueError(_BAD)
        for reference, change, initial in ((self.lesson_ref, self.lesson_change, self.before_lesson_usd),
                                           (self.filing_review_ref, self.filing_change, self.before_review_usd)):
            if (bool(reference) != bool(change) or not isinstance(initial, str)
                    or initial and (not reference or not _USD.fullmatch(initial))):
                raise ValueError(_BAD)

    @property
    def has_context(self):
        return bool(self.reason or self.alternative or self.thesis_ref or self.lesson_ref or self.filing_review_ref)

    def identity_fields(self):
        """Keep earlier assessment IDs stable when reading a history with newer bounded estimates."""
        item = asdict(self)
        if not self.range_confidence:
            item.pop("range_confidence")
        if not self.filing_review_ref:
            for name in ("filing_review_ref", "filing_change", "before_review_usd"):
                item.pop(name)
        if not self.measure_ref:
            item.pop("measure_ref")
            item.pop("measure_rule")
        if not self.review_when:
            for name in ("review_when", "review_usd", "review_by"):
                item.pop(name)
        if not self.lesson_ref:
            for name in ("lesson_ref", "lesson_change", "before_lesson_usd"):
                item.pop(name)
        if not self.low_usd:
            item.pop("low_usd")
            item.pop("high_usd")
        return item

    def test_result(self, value):
        """A strict owner-defined review trigger, independent of forecast accuracy."""
        if not self.review_when or value is None:
            return None
        limit = Decimal(self.review_usd)
        return value < limit if self.review_when == "Below" else value > limit

    def test_label(self, reported=None, *, today=None, accepted_at=None):
        if not self.review_when:
            return ""
        label = (f"Revisit if {_BASES[self.basis].lower()} is {self.review_when.lower()} "
                 f"USD {Decimal(self.review_usd):,f}")
        if self.review_by:
            label += " · Review by " + self.review_by
        hit = self.test_result(reported)
        if hit is not None:
            label += " · Review condition met" if hit else " · Review condition not met"
            if self.review_by and accepted_at:
                accepted = accepted_at.astimezone(timezone.utc).date()
                due = _iso_date(self.review_by)
                timing = "Before" if accepted < due else "After" if accepted > due else "On"
                label += f" · 10-Q accepted {accepted} UTC · {timing} review date"
        elif today and self.review_by and today > _iso_date(self.review_by):
            label += " · Review date passed · result currently unverified"
        return label

    @property
    def range_label(self):
        if not self.low_usd:
            return ""
        chance = f" · My confidence {self.range_confidence}%" if self.range_confidence else ""
        return f"My range · USD {Decimal(self.low_usd):,f} to {Decimal(self.high_usd):,f}{chance}"

    def range_distance(self, reported):
        """Signed USD to the closest boundary, or zero anywhere inside the closed interval."""
        low, high = Decimal(self.low_usd), Decimal(self.high_usd)
        return reported - min(high, max(low, reported))

    def range_result(self, reported):
        if not self.low_usd:
            return ""
        distance = self.range_distance(reported)
        if distance < 0:
            return f"USD {-distance:,f} below my range"
        if distance > 0:
            return f"USD {distance:,f} above my range"
        return "Within my range"


def _packet(rows):
    """Keep bare estimates in their original format, including in a mixed history."""
    entries = []
    for row in rows:
        item = row.identity_fields()
        if not row.has_context:
            for field in ("reason", "alternative", "thesis_ref"):
                item.pop(field)
        entries.append(item)
    schema = _WITH_REASONS if any(row.has_context for row in rows) else _SCHEMA
    if any(row.low_usd for row in rows):
        schema = _WITH_RANGES
    if any(row.lesson_ref for row in rows):
        schema = _WITH_LESSONS
    if any(row.review_when for row in rows):
        schema = _WITH_TESTS
    if any(row.measure_ref for row in rows):
        schema = _WITH_OPERATING_TESTS
    if any(row.filing_review_ref for row in rows):
        schema = _WITH_FILING_REVIEWS
    if any(row.range_confidence for row in rows):
        schema = _WITH_CONFIDENCE
    return dict(schema=schema, entries=entries)


def _theses(root, key):
    """A journal revision belongs to the exact local issuer. Do not copy note content into estimates."""
    notes = load_company_notes(CompanyNotesScope("local", *key), project_root=root)
    return _thesis_index(notes, key)


def _thesis_index(notes, key):
    return {sha256(_json([key, asdict(t)])).hexdigest(): t for t in notes.journal if t.entry_type == "thesis"}


def _current_thesis(root, key, cutoff):
    # The append-only journal validates that each revision supersedes the previous one.
    latest = next(reversed(_theses(root, key).items()), None)
    if latest and _parse_timestamp("recorded_at", latest[1].recorded_at) <= cutoff:
        return latest
    return "", None


def render_estimate_context(st, entry, project_root, cache):
    """Display only context the owner explicitly locked, never the most recent thesis by default."""
    lines = []
    linked = None
    if entry.reason:
        lines.append("My assumption · " + entry.reason)
    if entry.alternative:
        lines.append("Alternative explanation · " + entry.alternative)
    if entry.lesson_ref:
        lines.append("My use of an earlier lesson at lock · " + entry.lesson_change)
        if entry.before_lesson_usd:
            lines.append(f"My earlier estimate · USD {Decimal(entry.before_lesson_usd):,f} · "
                         f"Locked · USD {Decimal(entry.usd):,f}")
    if entry.filing_review_ref:
        lines.append("How I used the filing review · " + entry.filing_change)
        if entry.before_review_usd:
            lines.append(f"Before review (recalled at lock) · USD {Decimal(entry.before_review_usd):,f} · "
                         f"Locked · USD {Decimal(entry.usd):,f}")
    if entry.thesis_ref:
        key = entry.ticker, entry.sec_cik
        if key not in cache:
            try:
                cache[key] = _theses(project_root, key)
            except (ValueError, OSError, RecursionError):
                cache[key] = {}
        thesis = cache[key].get(entry.thesis_ref)
        if thesis and _parse_timestamp("recorded_at", thesis.recorded_at) <= _utc_timestamp(entry.saved_at):
            linked = thesis
            lines.append(f"Linked thesis · {thesis.recorded_at} · {thesis.summary}")
        else:
            lines.append("Linked thesis unavailable. Check the original revision in Notes.")
    if lines:
        st.text("\n".join(lines), width="stretch")
    else:
        st.caption("No reasoning or thesis was linked when this estimate was saved.")
    return linked


def _validate(rows, now):
    seen = set()
    previous = None
    for row in rows:
        when = _utc_timestamp(row.saved_at)
        key = row.sec_cik, row.end, row.basis in _INCOME
        if when > now or (previous and previous > when) or key in seen:
            raise ValueError(_BAD)
        seen.add(key)
        previous = when


def _read(fd):
    revision = _file_revision(fd, _FILE, _LIMIT)
    if revision is None:
        return (), None
    with os.fdopen(os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
            raise ValueError(_BAD)
        raw = stream.read(_LIMIT + 1)
    packet = _json_object(raw, _BAD)
    if (len(raw) != info.st_size or packet.pop("sha256", None) != sha256(_json(packet)).hexdigest()
            or set(packet) != {"schema", "entries"}
            or packet["schema"] not in (_SCHEMA, _WITH_REASONS, _WITH_RANGES, _WITH_LESSONS, _WITH_TESTS,
                                        _WITH_OPERATING_TESTS, _WITH_FILING_REVIEWS, _WITH_CONFIDENCE)
            or not isinstance(packet["entries"], list) or not packet["entries"]):
        raise ValueError(_BAD)
    try:
        rows = tuple(Expectation(**entry) for entry in packet["entries"])
    except TypeError as exc:
        raise ValueError(_BAD) from exc
    if packet != _packet(rows):
        raise ValueError(_BAD)
    _validate(rows, _now())
    return rows, revision


def expectations(root):
    """Read and validate the complete append-only record, including former holdings."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


class _FilingReviewChanged(ValueError):
    """The private interpretation or a source changed before the forecast was locked."""


class _KpiChanged(ValueError):
    """The optional filing comparison shown in the draft is no longer current."""


class _GuidanceChanged(ValueError):
    """The preview cannot be confirmed under the private history lock."""


class _MarginsChanged(ValueError):
    """A previously displayed 10-Q comparison no longer matches."""


class _ReplayChanged(ValueError):
    """The signed errors or the draft being tested have changed since preview."""


@dataclass(frozen=True)
class _GuidancePreview:
    revenue: tuple | str | None
    operating: str | None
    test: str = ""
    earlier_tests: str = ""
    monitor_revision: tuple | None = None
    margins: tuple = ()
    replay: tuple = ()
    operating_baseline: str = ""
    prior_year: tuple = ()
    compared: bool = False
    previous_quarter: tuple = ()
    challenge: tuple = ()
    calibration: tuple = ()
    calibrated: bool = False
    prediction_ranges: tuple = ()
    prior_measures: tuple = ()
    analogies: tuple = ()
    thesis_warning: tuple = ()
    first_range: tuple = ()
    pair_warning: tuple = ()
    sales_warning: tuple = ()
    model_history: tuple = ()


def _current_inventory(key, inventory, cutoff, *, coverage=None, checks=None):
    """Expired receipts can explain history, but cannot support a new estimate or flag a pattern."""
    if coverage is not None and coverage.get(key) != "Checked":
        return None
    checked = validated_filing_inventory(inventory, ticker=key[0], expected_cik=key[1], as_of=cutoff)
    if checked and (coverage is not None or checks is not None):
        check = (checks or {}).get(key, {})
        if (check.get("filing_status") != "checked" or check.get("filing_comparison_incomplete")
                or _utc_timestamp(check.get("filing_success_at")) != _utc_timestamp(checked["observed_at"])):
            return None
    return checked


def _test_signature(row, *, compared=False):
    if not (compared or row.measure_ref or row.review_when or row.lesson_ref or row.filing_review_ref
            or row.range_confidence):
        return ""
    amounts = (row.usd, row.low_usd, row.high_usd, row.review_usd, row.before_lesson_usd)
    cents = [int(Decimal(value) * 100) if value else None for value in amounts]
    test = (row.reason, row.alternative, row.measure_ref, row.measure_rule) if row.measure_ref else None
    fields = [row.ticker, row.sec_cik, row.start, row.end, row.basis, cents, test, row.review_when,
              row.review_by, row.lesson_ref, row.lesson_change]
    if row.filing_review_ref:
        fields.extend((row.filing_review_ref, row.filing_change, row.before_review_usd))
    if row.range_confidence:
        fields.append(row.range_confidence)
    return sha256(_json(fields)).hexdigest()


def _save(root, identities, revision, key, start, end, basis, usd, *, reason="", alternative="", thesis_ref="",
          low_usd="", high_usd="", lesson_ref="", lesson_change="", before_lesson_usd="", snapshot=None, inventory=None,
          review_when="", review_usd="", review_by="", guidance_receipt=None, measure_ref="", measure_rule="",
          history=(), lesson_context=None, kpi_context=None, filing_context=None, judgment=None,
          filing_review_ref="", filing_change="", before_review_usd="", rule_context=None, range_confidence="",
          repeat_state=None):
    if not positions_enabled("local") or key not in identities:
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        tracked = _read_list(fd, "local")
        sheet = _profile(fd, tracked)
        rows, actual = _read(fd)
        if (sheet.unmatched or tuple(p.identity for p in sheet.positions) != identities or actual != revision):
            raise ValueError(_BAD)
        now = _now()
        if judgment:
            from src.holdings_filing_followups import verify_draft_judgment
            try:
                verify_draft_judgment(fd, sheet, key, now, judgment)
            except (ValueError, OSError, RecursionError) as exc:
                raise _FilingReviewChanged(_BAD) from exc
        if filing_review_ref and (not filing_context or filing_context.reference != filing_review_ref):
            raise _FilingReviewChanged(_BAD)
        if filing_context:
            issuer = next(i for i in tracked if (i.ticker, i.sec_cik) == key)
            try:
                filing_context.verify(root, fd, now, sheet, issuer, start)
            except (ValueError, OSError, RecursionError) as exc:
                raise _FilingReviewChanged(_BAD) from exc
        if kpi_context:
            from src.holdings_test_review_store import kpi_evidence_current
            reading, monitor, profile_version, thesis_version = kpi_context
            if (not sheet.confirmed or sheet.revision != profile_version or reading.identity != key
                    or (thesis_version and _current_thesis(root, key, now)[0] != thesis_version)
                    or not kpi_evidence_current(root, fd, reading, now, monitor)):
                raise _KpiChanged(_BAD)
        row = Expectation(*key, start, end, basis, usd, now.isoformat(), reason, alternative, thesis_ref,
                          low_usd, high_usd, lesson_ref, lesson_change, before_lesson_usd,
                          review_when, review_usd, review_by, measure_ref, measure_rule,
                          filing_review_ref, filing_change, before_review_usd, range_confidence)
        if lesson_ref or lesson_context or guidance_receipt is not None:
            inventory = _current_inventory(key, inventory, now)
        if guidance_receipt is not None or measure_ref:
            from src.holdings_guidance import guidance_still_matches
            from src.holdings_measure_guidance import preview_still_matches
            if (not isinstance(guidance_receipt, _GuidancePreview)
                    or guidance_receipt.test != _test_signature(row, compared=guidance_receipt.compared)
                    or (measure_ref and not guidance_receipt.operating)):
                raise _GuidanceChanged(_BAD)
            revenue, operating = guidance_receipt.revenue, guidance_receipt.operating
            if guidance_receipt.model_history:
                from src.holdings_draft_benchmark import still_matches as same_model
                try:
                    valid = same_model(root, fd, sheet, rows, row, rule_context, now, repeat_state,
                                       guidance_receipt.model_history)
                except (ValueError, OSError, RecursionError, KeyError) as exc:
                    raise _ReplayChanged(_BAD) from exc
                if not valid:
                    raise _ReplayChanged(_BAD)
            if guidance_receipt.sales_warning:
                from src.holdings_repeat_draft import still_matches as same_sales
                try:
                    valid = same_sales(root, fd, sheet, row, rule_context, now, repeat_state,
                                       guidance_receipt.sales_warning)
                except (ValueError, OSError, RecursionError, KeyError) as exc:
                    raise _ReplayChanged(_BAD) from exc
                if not valid:
                    raise _ReplayChanged(_BAD)
            if guidance_receipt.pair_warning:
                from src.holdings_pair_draft import still_matches as same_pair
                try:
                    if not same_pair(root, fd, sheet, row, rule_context, now, guidance_receipt.pair_warning):
                        raise _ReplayChanged(_BAD)
                except (ValueError, OSError, RecursionError, KeyError) as exc:
                    raise _ReplayChanged(_BAD) from exc
            if guidance_receipt.first_range:
                from src.holdings_revision_bands import still_matches as same_first
                try:
                    if not same_first(fd, sheet, row, now, guidance_receipt.first_range):
                        raise _ReplayChanged(_BAD)
                except (ValueError, OSError, RecursionError) as exc:
                    raise _ReplayChanged(_BAD) from exc
            if guidance_receipt.thesis_warning:
                from src.holdings_thesis_preview import still_matches as same_warning
                try:
                    if not same_warning(root, fd, sheet, row, rule_context, now, guidance_receipt.thesis_warning):
                        raise _ReplayChanged(_BAD)
                except (ValueError, OSError, RecursionError, KeyError) as exc:
                    raise _ReplayChanged(_BAD) from exc
            if guidance_receipt.analogies:
                from src.holdings_draft_analogies import still_matches as same_analogies
                try:
                    valid = same_analogies(root, fd, sheet, rows, row, rule_context, now,
                                           guidance_receipt.analogies)
                except (ValueError, OSError, RecursionError) as exc:
                    raise _ReplayChanged(_BAD) from exc
                if not valid:
                    raise _ReplayChanged(_BAD)
            if guidance_receipt.prior_measures:
                from src.holdings_prior_measures import still_matches as measures_match
                try:
                    matched = measures_match(root, fd, sheet, rows, row, rule_context, now,
                                             guidance_receipt.prior_measures)
                except (ValueError, OSError, RecursionError) as exc:
                    raise _ReplayChanged(_BAD) from exc
                if not matched:
                    raise _ReplayChanged(_BAD)
            if guidance_receipt.prediction_ranges:
                from src.holdings_prediction_alignment import still_matches as predictions_match
                try:
                    matched = predictions_match(fd, sheet, row, now, guidance_receipt.prediction_ranges, rows)
                except (ValueError, OSError, RecursionError) as exc:
                    raise _ReplayChanged(_BAD) from exc
                if not matched:
                    raise _ReplayChanged(_BAD)
            if guidance_receipt.calibration:
                from src.holdings_rule_calibration import still_matches
                try:
                    current = still_matches(root, fd, sheet, rows, row, rule_context, now, guidance_receipt.calibration)
                except (ValueError, OSError, RecursionError) as exc:
                    raise _ReplayChanged(_BAD) from exc
                if not current:
                    raise _ReplayChanged(_BAD)
            sequential = bool(guidance_receipt.previous_quarter) or any(sequential_predictions(row))
            if guidance_receipt.margins or guidance_receipt.replay or guidance_receipt.prior_year or sequential:
                issuer = next(i for i in tracked if (i.ticker, i.sec_cik) == key)
            if sequential:
                _, receipt = _sequential_preview(issuer, row, snapshot, inventory, now)
                if receipt != guidance_receipt.previous_quarter:
                    raise _ReplayChanged(_BAD)
            if guidance_receipt.replay:
                if _error_replay(issuer, rows, row, snapshot, inventory, now) != guidance_receipt.replay:
                    raise _ReplayChanged(_BAD)
            if guidance_receipt.margins or guidance_receipt.prior_year:
                pair = [e for e in rows if (e.ticker, e.sec_cik, e.start, e.end) == (*key, start, end)]
                if guidance_receipt.margins and (
                        _margin_history(issuer, [*pair, row], snapshot, inventory, now) != guidance_receipt.margins):
                    raise _MarginsChanged(_BAD)
                if guidance_receipt.prior_year:
                    prior = prior_year_estimate_basis(issuer, [*pair, row], snapshot, inventory, now)
                    if _prior_receipt(prior, [*pair, row]) != guidance_receipt.prior_year:
                        raise _ReplayChanged(_BAD)
            if revenue is not None and not guidance_still_matches(fd, row, revenue, confirmed=sheet.confirmed):
                raise _GuidanceChanged(_BAD)
            if operating is not None and (not sheet.confirmed or not preview_still_matches(fd, row, operating)):
                raise _GuidanceChanged(_BAD)
            if measure_ref:
                from src.holdings_operating_test import history_still_matches
                from src.personal_refresh_store import monitor_cache_revision
                if (guidance_receipt.earlier_tests
                        and monitor_cache_revision(fd, "local") != guidance_receipt.monitor_revision):
                    raise _GuidanceChanged(_BAD)
                receipts = (guidance_receipt.earlier_tests, guidance_receipt.operating_baseline)
                if not history_still_matches(fd, row, history, receipts):
                    raise _GuidanceChanged(_BAD)
        if lesson_ref or lesson_context:
            from src.holdings_estimate_outcomes import _other_assessment, _previous_lesson, lesson_reference
            issuer = next(i for i in tracked if (i.ticker, i.sec_cik) == key)
            draft = dict(root=root, cutoff=now, start=_iso_date(start), end=_iso_date(end), basis=basis,
                         locked_at=now if lesson_ref else None, directory=fd)
            prior = _previous_lesson(issuer, rows, snapshot, inventory, **draft)
            if not prior or (lesson_ref and lesson_reference(prior[1]) != lesson_ref):
                raise ValueError(_BAD)
            if lesson_context:
                # Recheck the other judgment without attaching it to the locked estimate.
                other = _other_assessment(issuer, rows, snapshot, inventory, prior, draft)
                if lesson_context != (lesson_reference(prior[1]), lesson_reference(other[1]) if other else None):
                    raise _ReplayChanged(_BAD)
        if thesis_ref and _current_thesis(root, key, now)[0] != thesis_ref:
            raise ValueError(_BAD)
        if any(r.sec_cik == row.sec_cik and r.end == row.end and r.start != row.start for r in rows):
            raise ValueError(_BAD)
        updated = (*rows, row)
        _validate(updated, now)
        packet = _packet(updated)
        raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n"
        if len(raw) > _LIMIT:
            raise ValueError(_BAD)
        _publish_private_file(fd, _FILE, raw)
        return updated


@dataclass(frozen=True)
class ReportedQuarter:
    identity: tuple[str, str]
    period: FilingPeriod
    accepted_at: datetime
    figures: dict[str, Decimal]
    conflicts: frozenset[str] = frozenset()

    def conflict_message(self, entries):
        labels = sorted({_BASES[e.basis].lower() for e in entries if e.basis in self.conflicts})
        return ("Saved copies of this 10-Q contain conflicting " + " and ".join(labels) + ". "
                "Check the original filing before comparing.") if labels else ""

    def matches(self, entry):
        return (self.identity == (entry.ticker, entry.sec_cik)
                and (self.period.start, self.period.end) == (entry.start, entry.end)
                and entry.basis in self.figures)

    def difference(self, entry):
        if not self.matches(entry):
            raise ValueError(_BAD)
        target, value = Decimal(entry.usd), self.figures[entry.basis]
        delta = value - target
        percent = f" ({delta / target:+.2%})" if target > 0 else ""
        return f"Reported USD {value:,f} · Difference {delta:+,f}{percent}"


def _reported_figures(context, quarter):
    revenue = quarter.facts.get("revenue")
    if not revenue or revenue.definition[0] != "us-gaap":
        return {}
    figures = {}
    concept = revenue.definition[1]
    if concept in _BASES and concept not in _INCOME:
        figures[concept] = Decimal(str(revenue.value))
    income = _quarter_fields(context, quarter).get("net_income")
    if income and income["concept"] in _INCOME:
        figures[income["concept"]] = Decimal(str(income["value"]))
    return figures


def _direct_quarter(issuer, snapshot, inventory, cutoff, end=None):
    """Return the requested direct quarter, or the latest only when no date was supplied."""
    pending = "No matching direct 10-Q in saved statements. Refresh in Workbench."
    checked = _inventory(issuer, inventory, cutoff)
    if inventory is not None and not checked:
        return None, "Filing check could not be verified."
    if snapshot is None:
        return None, pending
    try:
        scope = dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik, profile_key="local")
        context = _validate_snapshot(latest_snapshot(snapshot), scope=scope)["context"]
        observed = _utc_timestamp(context["observed_at"])
        if not observed or observed > cutoff:
            raise ValueError(_BAD)
        saved = context["filing_inventory"]
        latest = end is None
        if latest:
            anchor = saved["latest"]["quarterly"]
            current = checked["latest"]["quarterly"] if checked else anchor
            if not anchor or not current or not same_filing_metadata(anchor, current):
                return None, "Latest filing changed or incomplete. Refresh statements."
            end = anchor["period_end"]
        if any(r["period_end"] == end and r["amendment"] for packet in (saved, checked) if packet
               for r in packet["periods"]["quarterly"]):
            return None, "10-Q amendment requires review."
        filings = [r for r in saved["periods"]["quarterly"] if r["period_end"] == end]
        history = _verified_periods(context, as_of=observed, current_only=False)
        matches = [q for q in history if q.kind == "quarterly" and q.end == end]
        if len(filings) != 1 or len(matches) != 1:
            return None, pending
        q = matches[0]
        accepted = _utc_timestamp(filings[0]["accepted_at"])
        if (q.form != "10-Q" or q.currency != "USD" or q.accession != filings[0]["accession"]
                or not end < q.filed <= q.observed_at[:10] or not _iso_date(end) < accepted.date() or accepted > cutoff
                or (latest and q not in _verified_periods(context, as_of=observed, current_only=True))):
            return None, pending
        if not _source_retained(q, saved, checked or saved):
            return None, "Filing changed or incomplete. Refresh statements."
        figures = _reported_figures(context, q)
        disputed = (snapshot.disputed(q, context, checked or saved, cutoff)
                    if isinstance(snapshot, QuarterSources) else ())
        q = _without_disputes(q, disputed)
        conflicts = frozenset(b for b in figures if ("net_income" if b in _INCOME else "revenue") in disputed)
        for basis in conflicts:
            del figures[basis]
        return ReportedQuarter((issuer.ticker, issuer.sec_cik), q, accepted, figures, conflicts), ""
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None, "Saved statements could not be verified."


def comparable_year_ago(issuer, period, snapshot, checked, now):
    """Require a single direct quarter in the checked inventory and comparable dates at both ends."""
    end = _iso_date(period.end)
    candidates = {r["period_end"] for r in checked["periods"]["quarterly"]
                  if 350 <= (end - _iso_date(r["period_end"])).days <= 380}
    if len(candidates) != 1:
        return None
    prior, _ = _direct_quarter(issuer, snapshot, checked, now, candidates.pop())
    return prior if prior and _same_year_interval(prior.period, period) else None


def prior_year_estimate_basis(issuer, entries, snapshot, inventory, now):
    """Find one comparable direct quarter, filed before these personal estimates were locked."""
    if not entries or not inventory or not snapshot:
        return None
    first = entries[0]
    if any((e.ticker, e.sec_cik, e.start, e.end) != (issuer.ticker, issuer.sec_cik, first.start, first.end)
           or _utc_timestamp(e.saved_at) > now for e in entries):
        return None
    checked = _inventory(issuer, inventory, now)
    if not checked:
        return None
    prior = comparable_year_ago(issuer, first, snapshot, checked, now)
    if (prior and all(prior.accepted_at < _utc_timestamp(e.saved_at) for e in entries)
            and any(e.basis in prior.figures for e in entries)):
        return prior
    return None


def prior_quarter_estimate_basis(issuer, entry, snapshot, inventory, now):
    """Use a direct, adjacent original 10-Q that was public before this particular forecast."""
    from src.holding_disclosures import original_period_filing
    from src.reported_earnings import _adjacent_quarters

    locked = _utc_timestamp(entry.saved_at)
    if (entry.ticker, entry.sec_cik) != (issuer.ticker, issuer.sec_cik) or locked > now or not snapshot:
        return None
    checked = _inventory(issuer, inventory, now)
    start = _iso_date(entry.start)
    if not checked or start == datetime.min.date():
        return None
    end = (start - timedelta(days=1)).isoformat()
    original = original_period_filing(checked, end)
    if not original or original["form"] != "10-Q":
        return None
    prior, _ = _direct_quarter(issuer, snapshot, checked, now, end)
    if (prior and prior.period.accession == original["accession"] and entry.basis in prior.figures
            and _adjacent_quarters(prior.period, entry) and prior.accepted_at < locked):
        return prior
    return None


def _sequential_preview(issuer, draft, snapshot, inventory, now):
    predictions = sequential_predictions(draft)
    if not any(predictions):
        return None, ()
    prior = prior_quarter_estimate_basis(issuer, draft, snapshot, inventory, now)
    # A newly available comparison also requires another preview.
    receipt = _prior_receipt(prior, [draft], predictions=sequential_predictions) if prior else (predictions,)
    return prior, receipt


def render_event_estimates(st, issuer, end, entries, snapshot, inventory, now, *, upcoming, guidance=()):
    target = issuer.ticker, issuer.sec_cik, end
    matched = [e for e in entries if (e.ticker, e.sec_cik, e.end) == target and _utc_timestamp(e.saved_at) <= now]
    if not matched:
        return
    if upcoming:
        if len({e.start for e in matched}) != 1:
            st.caption(f"{issuer.ticker} · Check conflicting start dates for {end} in Financials.")
        else:
            _preview(st, issuer, matched, snapshot, inventory, now)
            if guidance:
                from src.holdings_guidance import preview_guidance
                preview_guidance(st, matched, guidance)
    st.button(f"Review {issuer.ticker} estimates for {end}", key="hp-event-estimates-" + issuer.sec_cik,
              on_click=st.session_state.update, args=({"hp-section": "Financials", "hp-expectation-focus": target},))


def _income_effects(base_sales, base_income, sales, income, *, places=2):
    """Hold the starting margin fixed first. Round once and give the remainder to margin."""
    sales_effect = round((sales - base_sales) * base_income / base_sales, places)
    return sales_effect, income - base_income - sales_effect


def _margin_pair(entries):
    if len(entries) != 2:
        return None
    revenue, income = sorted(entries, key=lambda entry: entry.basis in _INCOME)
    if (revenue.basis in _INCOME or income.basis not in _INCOME
            or (revenue.ticker, revenue.sec_cik, revenue.start, revenue.end)
            != (income.ticker, income.sec_cik, income.start, income.end) or Decimal(revenue.usd) <= 0):
        return None
    return revenue, income


def _expected_margin(entries, prior):
    if not (pair := _margin_pair(entries)):
        return ""
    revenue, income = pair
    sales, profit = Decimal(revenue.usd), Decimal(income.usd)
    with localcontext() as ctx:
        ctx.prec = 60
        margin = 100 * profit / sales
        text = f"My implied margin · {view.pct(margin, signed=False)} · {_BASES[income.basis]} divided by revenue"
        if not prior or any(e.basis not in prior.figures for e in entries):
            return text
        past_sales, past_income = prior.figures[revenue.basis], prior.figures[income.basis]
        if past_sales <= 0:
            return text
        past_margin = 100 * past_income / past_sales
        dollars = _income_effects(past_sales, past_income, sales, profit)
        return (f"{text}\nPrior year {view.pct(past_margin, signed=False)} · "
                f"Implied change {view.pct(margin - past_margin, unit=' pp')}\n"
                f"Expected income change {view.exact_usd(profit - past_income, signed=True)} · "
                f"At last year’s margin, revenue effect {view.exact_usd(dollars[0], signed=True)} · "
                f"Margin effect {view.exact_usd(dollars[1], signed=True)}")


@dataclass(frozen=True)
class _QuarterMargin:
    end: str
    sales: Decimal
    income: Decimal
    url: str
    filed: str
    accepted: datetime
    observed: str


def _margin_history(issuer, entries, snapshot, inventory, now):
    """Use direct, comparable 10-Qs available before either estimate. Keep gaps inside the window."""
    pair = _margin_pair(entries)
    if not pair or not snapshot or not (checked := _inventory(issuer, inventory, now)):
        return (), 0
    sales, income = pair
    locks = [_utc_timestamp(e.saved_at) for e in pair]
    if (sales.ticker, sales.sec_cik) != (issuer.ticker, issuer.sec_cik) or max(locks) > now:
        return (), 0
    first = min(locks)
    ends = sorted({r["period_end"] for r in checked["periods"]["quarterly"]
                   if r["period_end"] < sales.start and _iso_date(r["period_end"]) < first.date()},
                  reverse=True)[:4]
    duration = _iso_date(sales.end) - _iso_date(sales.start)
    rows = []
    for end in ends:
        quarter, _ = _direct_quarter(issuer, snapshot, checked, now, end)
        if (not quarter or quarter.accepted_at >= first or quarter.figures.get(sales.basis, 0) <= 0
                or income.basis not in quarter.figures):
            continue
        q = quarter.period
        if abs((_iso_date(end) - _iso_date(q.start) - duration).days) > 14:
            continue
        rows.append(_QuarterMargin(end, quarter.figures[sales.basis], quarter.figures[income.basis],
                                   q.source_url, q.filed, quarter.accepted_at, q.observed_at))
    return tuple(rows), len(ends)


def _margin_range_cases(revenue, income, periods):
    """Intersect the full sales interval with the income range and the strict review rule."""
    if not revenue.low_usd or Decimal(revenue.low_usd) <= 0 or not income.low_usd:
        return []

    def amount(value):
        if 0 < abs(value) < Decimal("0.01"):
            return "Loss under $0.01" if value < 0 else "Gain under $0.01"
        return view.money(value)

    rows = []
    with localcontext() as ctx:
        ctx.prec = 80
        for q in periods:
            # Keep all comparisons in units of income times historical sales. A loss reverses the endpoints.
            first, last = (Decimal(v) * q.income for v in (revenue.low_usd, revenue.high_usd))
            low, high = sorted((first, last))
            floor, ceiling = (Decimal(v) * q.sales for v in (income.low_usd, income.high_usd))
            if low >= floor and high <= ceiling:
                fit = "All"
            elif high < floor or low > ceiling:
                fit = "None"
            elif high == floor or low == ceiling:
                fit = "One endpoint"
            else:
                fit = "Some"
            row = (q.end, amount(first / q.sales), amount(last / q.sales), fit)
            if income.review_when:
                # Restrict to outcomes leaving the condition unmet, including equality at the threshold.
                threshold = Decimal(income.review_usd) * q.sales
                if income.review_when == "Below":
                    low = max(low, threshold)
                else:
                    high = min(high, threshold)
                below, above = low <= high and low < floor, low <= high and high > ceiling
                miss = "Both sides" if below and above else "Below" if below else "Above" if above else "None"
                row += (miss,)
            rows.append(row)
    return rows


def _render_margin_history(st, entries, history):
    from src.holdings_scenarios import scenario_dollars, scenario_rate

    periods, count = history
    revenue, income = _margin_pair(entries)
    sales, profit = Decimal(revenue.usd), Decimal(income.usd)
    rows, differences, links = [], [], []
    with localcontext() as context:
        context.prec = 60
        for q in periods:
            # Cross-multiply before division so exact matches never become tiny differences.
            gap = profit * q.sales - q.income * sales
            differences.append(gap)
            rows.append((q.end, view.pct(100 * q.income / q.sales, signed=False),
                         scenario_rate(100 * gap / (sales * q.sales), unit=" pp"),
                         scenario_dollars(sales * q.income / q.sales),
                         scenario_dollars(gap / q.sales, signed=True)))
            links.append(_link(q.url, f"{q.end} · 10-Q filed {q.filed}"))
    title = "Income at previously reported margins"
    columns = ("Quarter end", "Reported margin", "Draft margin gap", "At that margin", "Income gap")
    st.html(view._wrap(view._table(title, columns, rows)))
    st.caption(f"At your sales estimate of {view.exact_usd(sales)}, compare {_BASES[income.basis].lower()} "
               f"with each earlier margin. Gaps are your estimate minus that comparison. "
               f"{len(rows)} of {count} earlier 10-Q periods matched. Seasons may differ and periods can have gaps.")
    if len(rows) >= 2 and (min(differences) > 0 or max(differences) < 0):
        side = "above" if min(differences) > 0 else "below"
        st.caption(f"Your implied margin is {side} all {len(rows)} matched margins. What would explain the difference?")
    st.markdown(" · ".join(links), unsafe_allow_html=True)
    if cases := _margin_range_cases(revenue, income, periods):
        fields = ("Quarter end", "Income at low sales", "Income at high sales", "Sales values fitting income range")
        if income.review_when:
            fields += ("Possible miss without review",)
        st.html(view._wrap(view._table("Income across my sales range at earlier margins", fields, cases)))
        st.caption("Hold each reported margin fixed across your entire sales range. A negative margin means "
                   "a larger loss at higher sales. The fit includes the income endpoints and uses unrounded "
                   "values. These scenarios test which combinations fit. They cannot estimate probabilities.")
        if income.review_when:
            st.caption("The last column shows which side of your income range could be missed without triggering "
                       "your income rule. It checks the full interval, including amounts exactly at the threshold.")


def _prior_receipt(prior, matched, *, predictions=annual_predictions):
    if not prior:
        return ()
    comparisons = tuple((e.basis, prior.figures.get(e.basis),
                         predictions(e) if e.basis in prior.figures else None) for e in matched)
    return (prior.identity, prior.period.start, prior.period.end, prior.period.accession, prior.period.source_url,
            prior.accepted_at, comparisons)


def _preview(st, issuer, matched, snapshot, inventory, now, *, draft=None):
    prior = prior_year_estimate_basis(issuer, matched, snapshot, inventory, now)
    rows = []
    for entry in matched:
        expected = Decimal(entry.usd)
        previous = prior.figures.get(entry.basis) if prior else None
        amount, change = "—", "—"
        if previous is not None:
            amount = f"{previous:,f}"
            delta = expected - previous
            change = f"{delta:+,f}" + (f" ({delta / previous:+.2%})" if previous > 0 else "")
        estimate = f"{expected:,f}" + (f" · {entry.range_label}" if entry.low_usd else "")
        locked = "Draft" if entry is draft else _utc_timestamp(entry.saved_at).date()
        rows.append((_BASES[entry.basis], estimate, locked, amount, change))
    heading = "Unsaved preview" if draft else "My estimates"
    title = f"{heading} for {issuer.ticker} · {matched[0].start} to {matched[0].end}"
    st.markdown(f"**{title}**")
    st.html(view._wrap(view._table(title, ("Figure", "My USD estimate", "Locked UTC", "Prior year · USD",
                                          "Implied change · USD"), rows)))
    for row in matched:
        if row.review_when:
            st.caption(row.test_label())
            if row is draft and row.test_result(Decimal(row.usd)):
                st.caption("Your draft estimate already crosses this threshold. Check the direction and amount.")
    if draft:
        st.caption("Only the row marked Draft is unsaved. Preview again after editing. The prior-year 10-Q "
                   "must predate this preview and any paired lock. A dash means no verified match.")
        if prior and draft.basis in prior.figures:
            if check := year_ago_reasoning(draft, prior.figures[draft.basis]):
                st.text(check, width="stretch")
            st.text(year_ago_challenge(draft, prior.figures[draft.basis]), width="stretch")
        previous, receipt = _sequential_preview(issuer, draft, snapshot, inventory, now)
        if previous:
            st.text(sequential_reasoning(draft, previous.figures[draft.basis]), width="stretch")
            q = previous.period
            st.link_button(f"{issuer.ticker} · Previous 10-Q · {q.start} to {q.end} · Filed {q.filed}",
                           q.source_url, key="hp-draft-previous-" + issuer.sec_cik)
        elif receipt:
            st.caption("No matching adjacent 10-Q verified before this preview. "
                       "Check the quarter dates and measure. The sequential prediction remains open.")
    else:
        st.caption("Personal estimates only. Changes use the same US GAAP figure in a comparable prior-year "
                   "10-Q filed before the estimate was locked. A dash means no verified match.")
    if comparison := _expected_margin(matched, prior):
        st.text(comparison, width="stretch")
    if prior:
        q = prior.period
        st.link_button(f"{issuer.ticker} · 10-Q for {q.start} to {q.end} · Filed {q.filed}", q.source_url,
                       key="hp-event-prior-" + issuer.sec_cik)
    if draft:
        history = _margin_history(issuer, matched, snapshot, inventory, now)
        if history[0]:
            _render_margin_history(st, matched, history)
        return history if history[0] else (), _prior_receipt(prior, matched), receipt


def _assessment(entry, issuer, snapshot, inventory, cutoff, *, incomplete=False, quarters=None):
    """Use the same evidence for the dated comparison and its signed USD error."""
    if (entry.ticker, entry.sec_cik) != (issuer.ticker, issuer.sec_cik) or _utc_timestamp(entry.saved_at) > cutoff:
        return "Expectation outside this issuer or review date.", None
    if _iso_date(entry.end) >= cutoff.date():
        return "Waiting for the quarter to close.", None
    if incomplete:
        return "Refresh filings before comparing this estimate. The latest filing check is incomplete.", None
    # Revenue and income from the same quarter share one check within a single render.
    if quarters is None:
        quarters = {}
    key = entry.ticker, entry.sec_cik, entry.end
    if key not in quarters:
        quarters[key] = _direct_quarter(issuer, snapshot, inventory, cutoff, entry.end)
    result, reason = quarters[key]
    if not result:
        return reason, None
    q = result.period
    source = _link(q.source_url, f"10-Q filed {q.filed}")
    if issue := result.conflict_message([entry]):
        return f"{issue} · {source}", None
    if not result.matches(entry):
        return f"No matching dates and US GAAP figure in {source}.", None
    detail = f"{result.difference(entry)} · {source} · Observed {q.observed_at[:10]}"
    if entry.low_usd:
        detail += " · " + entry.range_result(result.figures[entry.basis])
    return detail, result.figures[entry.basis] - Decimal(entry.usd)


def _comparison(entry, issuer, snapshot, inventory, today):
    cutoff = min(_now(), datetime.combine(today, time.max, tzinfo=timezone.utc))
    return _assessment(entry, issuer, snapshot, inventory, cutoff)[0]


@dataclass(frozen=True)
class MatchedEstimate:
    entry: Expectation
    reported: Decimal

    @property
    def basis(self):
        return self.entry.basis

    @property
    def locked(self):
        return self.entry.saved_at[:10]

    @property
    def target(self):
        return Decimal(self.entry.usd)

    @property
    def label(self):
        return _BASES[self.basis]

    @property
    def difference(self):
        return self.reported - self.target

    def error_saved(self, previous):
        """Compare two point estimates of the same figure against a single reported outcome."""
        return abs(self.reported - previous) - abs(self.difference)


@dataclass(frozen=True)
class IncomeBridge:
    income: MatchedEstimate
    estimated_margin: Decimal
    reported_margin: Decimal
    revenue_effect: Decimal
    margin_effect: Decimal
    sales: MatchedEstimate

    def income_cases(self):
        """Replace one assumption at a time, then apply the same test to the actual income."""
        with localcontext() as ctx:
            ctx.prec = 80
            entry = self.income.entry
            at_sales = self.income.target * self.sales.reported / self.sales.target
            at_margin = self.income.reported * self.sales.target / self.sales.reported
            return (_condition_reading(entry, at_sales, scenario=True),
                    _condition_reading(entry, at_margin, scenario=True),
                    _condition_reading(entry, self.income.reported))

    def larger_effect(self):
        """Compare magnitudes on the displayed dollar bridge. Leave ties and exact hits unclassified."""
        sales, margin = abs(self.revenue_effect), abs(self.margin_effect)
        if self.income.difference and sales != margin:
            return "Revenue" if sales > margin else "Margin"
        return None


@dataclass(frozen=True)
class ExpectationReview:
    end: str
    lines: tuple[str, ...] = ()
    source_label: str = ""
    source_url: str = ""
    gap: str = ""
    accepted_at: datetime | None = None
    figures: tuple[MatchedEstimate, ...] = ()

    def income_bridge(self):
        """Attribute the signed income gap using the margin implied by this quarter's locked pair."""
        if len(self.figures) != 2 or self.gap:
            return None
        sales, income = sorted(self.figures, key=lambda figure: figure.basis in _INCOME)
        if not _margin_pair((sales.entry, income.entry)) or sales.entry.end != self.end or sales.reported <= 0:
            return None
        with localcontext() as context:
            context.prec = 60
            revenue_effect, margin_effect = _income_effects(sales.target, income.target, sales.reported, income.reported)
            return IncomeBridge(income, 100 * income.target / sales.target, 100 * income.reported / sales.reported,
                                revenue_effect, margin_effect, sales)


def expectation_review(issuer, entries, snapshot, inventory, *, now, baseline, incomplete):
    """Only the latest closed estimate period can prompt. Refresh time never reopens a review."""
    key = issuer.ticker, issuer.sec_cik
    closed = [e for e in entries if (e.ticker, e.sec_cik) == key and _utc_timestamp(e.saved_at) <= now
              and _iso_date(e.end) < now.date()]
    if not closed:
        return None
    end = max(e.end for e in closed)
    if incomplete:
        return ExpectationReview(end, gap=f"Refresh filings before checking estimates for {end}.")
    quarter, reason = _direct_quarter(issuer, snapshot, inventory, now, end)
    if not quarter:
        return ExpectationReview(end, gap=f"Estimates for {end} · {reason}")
    if baseline and quarter.accepted_at <= baseline:
        return None
    latest = [e for e in closed if e.end == end]
    matched = [e for e in latest if quarter.matches(e)]
    lines = tuple(f"{_BASES[e.basis]} · Expected USD {Decimal(e.usd):,f} · {quarter.difference(e)}"
                  for e in matched)
    figures = tuple(MatchedEstimate(e, quarter.figures[e.basis]) for e in matched)
    gap = (f"Check dates and US GAAP definition for unmatched estimates ending {end} in Financials."
           if len(lines) < len(latest) else "")
    gap = quarter.conflict_message(latest) or gap
    q = quarter.period
    label = f"{q.start} to {q.end} · 10-Q filed {q.filed} · Observed {q.observed_at[:10]}"
    return ExpectationReview(end, lines, label, q.source_url, gap, quarter.accepted_at if lines else None, figures)


def _entry_coverage(st, rows, ids, first):
    """Show only quarters entered by the owner that still accept estimates."""
    periods = {key: {} for key in ids}
    for entry in rows:
        key = entry.ticker, entry.sec_cik
        if key in periods and _iso_date(entry.end) >= first:
            periods[key].setdefault(entry.end, []).append(entry)
    if any(periods.values()):
        table = []
        for (ticker, _), by_end in periods.items():
            if not by_end:
                table.append((ticker, "No dates entered", "—", "—"))
            for end, entries in sorted(by_end.items()):
                starts = {e.start for e in entries}
                dates = f"{entries[0].start} to {end}" if len(starts) == 1 else f"Check dates ending {end}"
                labels = {e.basis in _INCOME: _BASES[e.basis] for e in entries}
                table.append((ticker, dates, labels.get(False, "Open"), labels.get(True, "Open")))
        st.caption("Your current and upcoming quarters · Named figures are locked. Open means you can still "
                   "add that estimate. Dates come only from your entries.")
        columns = ("Holding", "Entered fiscal dates", "Revenue", "Income")
        st.html(view._wrap(view._table("Estimate coverage", columns, table)))
    return periods


def _accuracy(st, closed):
    if not closed:
        return
    rows = []
    for (ticker, _cik, basis, timing), gaps in sorted(closed.items()):
        matched = [gap for gap in gaps.values() if gap is not None]
        latest = max((end for end, gap in gaps.items() if gap is not None), default="—")
        count = len(matched)
        signed = absolute = directions = "—"
        if count:
            mean = round(sum(matched) / count, 2)
            signed = f"{mean:+,.2f}" if mean else "0.00"
            absolute = f"{sum(map(abs, matched)) / count:,.2f}"
            directions = f"{sum(v < 0 for v in matched)} / {matched.count(0)} / {sum(v > 0 for v in matched)}"
        rows.append((ticker, _BASES[basis], timing, f"{count} of {len(gaps)}", latest, signed, absolute, directions))
    st.markdown("**Historical estimate accuracy**")
    st.caption("Grouped by company, US GAAP definition and whether you saved before or during the quarter. "
               "Each matched quarter counts once, including losses and zeroes. A positive average gap means "
               "reported amounts exceeded your estimates. Absolute error ignores direction.")
    columns = ("Holding", "Figure", "Timing", "Matched / closed", "Latest matched end", "Avg gap · USD",
               "Mean absolute error · USD", "Reported below / equal / above")
    st.html(view._wrap(view._table("Historical estimate accuracy", columns, rows)))


def _comparable_sequence(older, newer):
    """Matching each period to the same draft does not guarantee a match between periods."""
    return older.end < newer.start and similar_quarter_length(older, _iso_date(newer.start), _iso_date(newer.end))


def _repeat_lesson(first, newer, accepted, source):
    """A lesson can inform reasoning without a measurable change in the estimate."""
    if not newer.lesson_ref:
        return "", ""
    if source and source[0].entry.end != first.entry.end:
        return f"The later estimate linked a lesson from a different quarter ({source[0].entry.end}).", ""
    if not source or source[0] != first or accepted >= _utc_timestamp(newer.saved_at):
        return "The lesson linked to the later estimate could not be verified.", ""
    message = f"You linked the {first.entry.end} lesson when locking the {newer.end} estimate."
    if not newer.before_lesson_usd:
        return message + " No earlier amount recorded.", newer.lesson_change
    if Decimal(newer.before_lesson_usd) == Decimal(newer.usd):
        return message + " You kept the same amount.", newer.lesson_change
    # The recent revisions table already shows the owner's note for changed amounts.
    return message, ""


def _repeat_context(older, newer, accepted, lesson=""):
    locked = _utc_timestamp(newer.saved_at)
    if accepted < locked:
        timing = "before the later lock"
        question = lesson or "Which figures, if any, did you use in the later estimate?"
    else:
        timing = "after the later lock" if accepted > locked else "at the same time as the later lock"
        question = "Check for an earlier release before treating this as a missed opportunity to learn."
        if lesson:
            question += " " + lesson
    return (f"The SEC accepted the {older.end} 10-Q at {accepted:%Y-%m-%d %H:%M:%S} UTC, {timing}. "
            f"You locked the {newer.end} estimate at {locked:%Y-%m-%d %H:%M:%S} UTC. {question}")


def _miss_scale(older, first_gap, newer, last_gap):
    """Measure each revenue miss against its own positive lock. Callers verify timing and both quarters."""
    if older.basis != newer.basis or older.basis in _INCOME:
        return ""
    first, last = Decimal(older.usd), Decimal(newer.usd)
    with localcontext() as ctx:
        ctx.prec = 80
        if min(first, last) <= 0 or first + first_gap < 0 or last + last_gap < 0:
            return ""
        a, b = abs(first_gap), abs(last_gap)
        delta = b * first - a * last
        dollars = "larger in dollars" if b > a else "smaller in dollars" if b < a else "the same dollar amount"
        relative = ("larger as a percentage" if delta > 0 else "smaller as a percentage" if delta < 0
                    else "the same percentage")
        earlier, later = 100 * a / first, 100 * b / last
        digits = 2
        while digits < 6 and (min(earlier, later) < Decimal("0.005") or
                              (delta and round(earlier, digits) == round(later, digits))):
            digits += 1

        def rate(value):
            return "under 0.000001%" if 0 < value < Decimal("0.000001") else f"{value:,.{digits}f}%"

        return (f"Absolute miss · USD {a:,.2f} → USD {b:,.2f} · {rate(earlier)} → {rate(later)} of each estimate. "
                f"Before rounding, the later miss was {dollars} and {relative}.")


def _range_replay(older, first_gap, newer, last_gap, accepted):
    """Change only the two dollar offsets around the later estimate. Both endpoints count as hits."""
    if not older.low_usd or not newer.low_usd or accepted >= _utc_timestamp(newer.saved_at):
        return ""
    first, last = Decimal(older.usd), Decimal(newer.usd)
    low = last + Decimal(older.low_usd) - first
    high = last + Decimal(older.high_usd) - first
    reported = last + last_gap
    replay = reported - min(high, max(low, reported))
    locked = newer.range_distance(reported)
    if bool(replay) == bool(locked):
        return ""

    def position(gap, label):
        if not gap:
            return f"inside the {label}"
        return f"{view.exact_usd(abs(gap))} {'below' if gap < 0 else 'above'} the {label}"

    if last_gap < 0:
        allowance, old_room, new_room = "Lower", last - low, last - Decimal(newer.low_usd)
    else:
        allowance, old_room, new_room = "Upper", high - last, Decimal(newer.high_usd) - last
    delta = abs(last_gap) - abs(first_gap)
    change = f"stayed at {view.exact_usd(abs(last_gap))}"
    if delta:
        change = f"{'rose' if delta > 0 else 'fell'} by {view.exact_usd(abs(delta))}"
    return (f"Earlier range offsets around the later estimate · {view.exact_usd(low)} to {view.exact_usd(high)}. "
            f"Filed {view.exact_usd(reported)} was {position(replay, 'replay')} and {position(locked, 'locked range')}. "
            f"{allowance} allowance {view.exact_usd(old_room)} → {view.exact_usd(new_room)}. "
            f"The point estimate’s absolute error {change}.")


def _repeat_history(st, periods, selection, current, resolve):
    """Compare the last two closed forecasts per definition and timing, including any held slots."""
    rows, choices, notes = [], {}, []
    for (ticker, cik, basis, timing), items in sorted(periods.items()):
        if len(items) < 2:
            continue
        (new, latest), (old, prior) = sorted(items, key=lambda item: item[0].end, reverse=True)[:2]
        if not prior or not latest or not _comparable_sequence(old, new):
            continue
        first = MatchedEstimate(old, prior.figures[basis])
        last = MatchedEstimate(new, latest.figures[basis])
        if not first.difference or not last.difference or (first.difference < 0) != (last.difference < 0):
            continue
        if not current((ticker, cik)):
            continue
        scale = _miss_scale(old, first.difference, new, last.difference)
        lesson, _ = _repeat_lesson(first, new, prior.accepted_at, resolve(new) if new.lesson_ref else None)
        replay = _range_replay(old, first.difference, new, last.difference, prior.accepted_at)
        if scale or lesson or replay:
            detail = " ".join(item for item in (scale, replay, lesson) if item)
            notes.append(f"{ticker} · {last.label} · {timing} · {old.end} → {new.end} · {detail}")
        direction = "Too high" if last.difference < 0 else "Too low"
        row = [ticker, last.label, timing, direction]
        for figure in (first, last):
            entry = figure.entry
            band = "No range"
            if entry.low_usd:
                distance = entry.range_distance(figure.reported)
                band = "Below" if distance < 0 else "Above" if distance > 0 else "Inside"
            row.extend((entry.end, view.exact_usd(figure.difference, signed=True), band))
            choices[f"{ticker} · {entry.end}"] = None
        row.append("Yes" if prior.accepted_at < _utc_timestamp(new.saved_at) else "No")
        rows.append(row)
    if not rows:
        return
    with st.expander(f"Repeated forecast misses · {len(rows)} comparisons"):
        columns = ("Holding", "Figure", "Timing", "Estimates", "Earlier end", "Gap", "vs range",
                   "Later end", "Gap", "vs range", "Earlier 10-Q accepted before later lock?")
        st.html(view._wrap(view._table("Repeated forecast misses", columns, rows)))
        for note in notes:
            st.caption(note)
        st.caption("The last two closed forecasts missed in the same direction. Gaps are reported minus estimated "
                   "USD. The periods may be nonconsecutive. SEC acceptance alone cannot show which facts you saw. "
                   "What assumption did you carry forward?")
        picker = "hp-repeat-" + selection

        def open_quarter():
            if (label := st.session_state.get(picker)) in choices:
                st.session_state[selection] = label

        st.selectbox("Inspect a repeated miss", tuple(choices), key=picker, index=None,
                     placeholder="Choose a saved quarter", on_change=open_quarter)


def _paired_errors(matches):
    """Both means and the direction counts use the exact same set of quarters."""
    if not matches:
        return ("—",) * 4
    from src.holdings_scenarios import scenario_dollars

    earlier, locked = zip(*matches, strict=True)
    saved = [a - b for a, b in matches]
    counts = f"{sum(n > 0 for n in saved)} / {saved.count(0)} / {sum(n < 0 for n in saved)}"
    count = len(matches)
    return (scenario_dollars(sum(earlier) / count), scenario_dollars(sum(locked) / count),
            scenario_dollars(sum(saved) / count, signed=True), counts)


def _baseline_history(st, closed, details, holdings, snapshots, inventories, cutoff):
    if not closed or not st.checkbox("Was my estimate closer than last year’s figure?", key="hp-estimate-baseline"):
        return
    samples = {group: [] for group in closed}
    evidence, sources, paired = [], {}, []
    for row, timing, _, current in details:
        key = row.ticker, row.sec_cik
        group = (*key, row.basis, timing)
        if not current:
            continue
        previous = prior_year_estimate_basis(holdings[key], [row], snapshots.get(key), inventories.get(key), cutoff)
        if not previous:
            continue
        figure = MatchedEstimate(row, current.figures[row.basis])
        prior = previous.figures[row.basis]
        paired.append((figure, prior))
        saved = figure.error_saved(prior)
        samples[group].append((abs(figure.reported - prior), abs(figure.difference)))
        evidence.append((row.ticker, figure.label, row.end, figure.locked, view.exact_usd(figure.target),
                         view.exact_usd(prior), view.exact_usd(figure.reported), view.exact_usd(saved, signed=True)))
        for period in (current.period, previous.period):
            sources[row.ticker, period.end] = period.source_url
    summary = []
    for group, matches in sorted(samples.items()):
        ticker, _, basis, timing = group
        prior, mine, saved, counts = _paired_errors(matches)
        summary.append((ticker, _BASES[basis], timing, f"{len(matches)} of {len(closed[group])}",
                        mine, prior, saved, counts))
    st.caption("Compare your point estimate with reusing the same quarter’s filed amount from last year. "
               "Both mean absolute errors use only paired quarters with the same definition and a prior "
               "10-Q accepted before your lock. Positive savings mean your estimate was closer.")
    columns = ("Holding", "Figure", "Timing", "Paired / closed", "My mean absolute error", "Last year’s mean absolute error",
               "Mean error saved", "Closer / tie / farther")
    st.html(view._wrap(view._table("My estimates versus last year", columns, summary)))
    render_overshoots(st, paired, "history")
    if evidence:
        with st.expander("Inspect paired estimates and filings"):
            columns = ("Holding", "Figure", "End", "Locked UTC", "My estimate", "Last year", "Reported", "Error saved")
            st.html(view._wrap(view._table("Paired quarters", columns, evidence)))
            with st.container(horizontal=True):
                for (ticker, end), url in sources.items():
                    st.link_button(f"{ticker} · 10-Q ended {end}", url, key=f"hp-baseline-{ticker}-{end}")
    return {figure.entry: amount for figure, amount in paired}


def _lesson_at_lock(row, issuer, active, snapshot, inventory, cutoff, root):
    """A later lesson cannot replace the one the owner used when locking this estimate."""
    from src.holdings_estimate_outcomes import _previous_lesson, lesson_reference

    try:
        prior = _previous_lesson(issuer, active, snapshot, inventory, root=root, cutoff=cutoff,
                                 start=_iso_date(row.start), end=_iso_date(row.end), basis=row.basis,
                                 locked_at=_utc_timestamp(row.saved_at), reference=row.lesson_ref)
    except (OSError, ValueError, RecursionError):
        return None
    if prior and lesson_reference(prior[1]) == row.lesson_ref:
        return prior


def _lesson_repeat(group, old, figure, revision):
    if not similar_quarter_length(old.entry, _iso_date(figure.entry.start), _iso_date(figure.entry.end)):
        return "Different length", "—"
    repeated = revision.repeat(old.difference, figure.reported)
    if repeated is None:
        return "Matched", "—"
    before, locked = repeated
    side = "Too high" if old.difference < 0 else "Too low"
    closer = figure.error_saved(revision.earlier) > 0
    group.setdefault(side, []).append((before, locked, locked and closer))
    label = {(True, True): "Both", (True, False): "Earlier only",
             (False, True): "Locked only", (False, False): "Neither"}
    return side, label[repeated]


def _lesson_counts(group):
    for side, cases in sorted(group.items()):
        yield side, len(cases), *(sum(column) for column in zip(*cases, strict=True))


def _compare_references(st, changed, baselines):
    """Reuse the two independently verified comparisons for the same locked entry."""
    if not changed:
        return
    if baselines is None:
        st.caption("Select “Was my estimate closer than last year’s figure?” above to compare the same "
                   "revisions against both starting points.")
        return
    rows = []
    outcomes = {(True, True): "Both", (True, False): "Earlier only",
                (False, True): "Last year only", (False, False): "Neither"}
    for figure, timing, (earlier, locked) in changed:
        entry = figure.entry
        if entry not in baselines:
            continue
        previous = abs(figure.reported - baselines[entry])
        rows.append((entry.ticker, figure.label, timing, entry.end, view.exact_usd(earlier), view.exact_usd(previous),
                     view.exact_usd(locked), outcomes[locked < earlier, locked < previous]))
    with st.expander("Did my revision beat both starting points?"):
        st.caption(f"{len(rows)} of {len(changed)} changed forecasts with verified lessons have a comparable "
                   "year-ago filing available at lock. Each row uses one reported result for all three absolute "
                   "errors. A tie does not count as closer.")
        if rows:
            columns = ("Holding", "Figure", "Timing", "End", "Earlier error", "Last year’s error", "Locked error",
                       "Locked closer than")
            st.html(view._wrap(view._table("Changed forecasts against both references", columns, rows)))
            st.caption("Earlier only means the revision helped but repeating last year’s figure was at least as "
                       "accurate. Last year only means the recalled estimate was at least as accurate as the lock.")


def _review_rule(entry):
    return f"{entry.review_when} {view.exact_usd(Decimal(entry.review_usd))}" if entry.review_when else "No rule"


def _rule_change(old, new):
    if not old.review_when:
        return "Added" if new.review_when else "No rule"
    if not new.review_when:
        return "Removed"
    if old.review_when != new.review_when:
        return "Switched side"
    delta = Decimal(new.review_usd) - Decimal(old.review_usd)
    return "Raised" if delta > 0 else "Lowered" if delta < 0 else "Unchanged"


def _rule_replay(old, new, later_amount):
    """Isolate a rule change from a change in the reported amount."""
    change = _rule_change(old, new)
    if not old.review_when and not new.review_when:
        return change
    status = {True: "Met", False: "Not met", None: "No rule"}
    return f"{change} · {status[old.test_result(later_amount)]} → {status[new.test_result(later_amount)]}"


def _render_lesson_conditions(st, pairs, scope):
    """Compare actual review rules linked by a verified lesson, regardless of recalled draft amount."""
    rows, choices = [], []
    for source, figure, url in pairs:
        previous, lesson, prior_url = source
        old, new = previous.entry, figure.entry
        if not (old.review_when or new.review_when) or not _comparable_sequence(old, new):
            continue
        rows.append((new.ticker, figure.label, old.end, _review_rule(old), _condition_reading(old, previous.reported),
                     new.end, _review_rule(new), _rule_replay(old, new, figure.reported),
                     _condition_reading(new, figure.reported)))
        choices.append((figure, old.end, lesson, prior_url, url))
    if not rows:
        return
    with st.expander("How did my review conditions change after a lesson?"):
        fields = ("Holding", "Figure", "Lesson quarter", "Earlier rule", "Earlier result", "Later quarter",
                  "Later rule", "Rule change · Both on later result", "Later result")
        st.html(view._wrap(view._table("Review conditions after verified lessons", fields, rows)))
        st.caption("Each result shows the filed amount, where it fell against its own range and whether the rule "
                   "was met. The arrow compares the earlier rule hypothetically applied to the later filing "
                   "with the actual later rule on that same amount. Raised and lowered compare dollar thresholds. "
                   "No recalled starting amount is required.")

        def describe(index):
            figure, end, *_ = choices[index]
            return f"{figure.entry.ticker} · {figure.label} · {end} → {figure.entry.end}"

        version = sha256(repr((rows, choices)).encode()).hexdigest()[:24]
        selected = st.selectbox("Inspect a lesson and its review conditions", range(len(rows)), index=None,
                                format_func=describe, key=f"hp-lesson-rules-{scope}-{version}")
        if selected is None:
            return
        figure, end, lesson, earlier, later = choices[selected]
        st.text(f"Lesson confirmed {lesson.reviewed_at[:10]} · {lesson.learning}\n"
                f"Use recorded at lock {figure.locked} · {figure.entry.lesson_change}", width="stretch")
        for quarter, url in ((end, earlier), (figure.entry.end, later)):
            st.link_button(f"{figure.entry.ticker} · 10-Q ended {quarter}", url,
                           key=f"hp-rule-source-{scope}-{version}-{quarter}")


def _revision_history(st, groups, baselines, current, resolve):
    if not groups or not st.checkbox("Did my revisions after lessons reduce forecast errors?",
                                     key="hp-estimate-revisions"):
        return
    summary, details, sources, repeats = [], [], {}, []
    reuse, lessons, revisions = [], {}, []
    conditions = []
    for (ticker, cik, basis, timing), closed in sorted(groups.items()):
        key = ticker, cik
        missing = 0
        pairs, group = [], {}
        linked = Counter(row.lesson_ref for row, _ in closed)
        by_lesson = {}
        for row, quarter in closed:
            if not row.before_lesson_usd:
                missing += 1
            if not quarter or (not row.before_lesson_usd and not current(key)):
                continue
            source = resolve(row)
            if not source:
                continue
            previous, lesson, url = source
            prior_end = previous.entry.end
            figure = MatchedEstimate(row, quarter.figures[basis])
            if current(key):
                conditions.append((source, figure, quarter.period.source_url))
            if not row.before_lesson_usd:
                continue
            earlier = Decimal(row.before_lesson_usd)
            errors = abs(figure.reported - earlier), abs(figure.difference)
            pairs.append(errors)
            if earlier != figure.target:
                revisions.append((figure, timing, errors))
            by_lesson.setdefault((prior_end, row.lesson_ref), []).append(errors if earlier != figure.target else None)
            lessons[row.lesson_ref] = f"{ticker} · {figure.label} · {prior_end} · {lesson.learning}"
            revision = ForecastRevision(earlier, figure.target)
            movement = revision.description(figure.reported)
            repeat = _lesson_repeat(group, previous, figure, revision)
            details.append((ticker, figure.label, timing, row.end, prior_end, movement, *repeat, view.exact_usd(earlier),
                            view.exact_usd(figure.target), view.exact_usd(figure.reported),
                            view.exact_usd(figure.error_saved(earlier), signed=True)))
            sources[ticker, prior_end] = url
            sources[ticker, row.end] = quarter.period.source_url
        held = len(closed) - len(pairs) - missing
        for (end, ref), verified in sorted(by_lesson.items()):
            changed = [pair for pair in verified if pair is not None]
            _, _, saved, counts = _paired_errors(changed)
            reuse.append((ticker, _BASES[basis], timing, end, f"{len(verified)} of {linked[ref]}",
                          len(verified) - len(changed), len(changed), counts, saved))
        repeats.extend((ticker, _BASES[basis], timing, *counts) for counts in _lesson_counts(group))
        summary.append((ticker, _BASES[basis], timing, f"{len(pairs)} of {len(closed)}", missing, held,
                        *_paired_errors(pairs)))
    st.caption("Only closed quarters with a recorded lesson count. Both amounts were entered at lock. "
               "The earlier amount is your recollection. Each pair uses the same reported result. "
               "Missing earlier amounts and unverified lessons or results are excluded from both means. "
               "Positive savings mean the locked estimate was closer. This cannot establish why it changed.")
    columns = ("Holding", "Figure", "Timing", "Paired / linked", "No earlier amount", "Unverified",
               "Earlier mean absolute error", "Locked mean absolute error", "Mean error saved", "Closer / tie / farther")
    st.html(view._wrap(view._table("Forecast revisions after lessons", columns, summary)))
    _render_lesson_conditions(st, conditions, "history")
    _compare_references(st, revisions, baselines)
    if repeats:
        columns = ("Holding", "Figure", "Timing", "Lesson estimate", "Pairs", "Earlier repeats",
                   "Locked repeats", "Closer but still repeated")
        st.html(view._wrap(view._table("Did the earlier forecast miss repeat?", columns, repeats)))
        st.caption("A repeat means the estimate missed on the same side as the lesson’s point forecast. "
                   "Earlier and locked amounts use the same later result. Count one pair per later forecast, "
                   "even when several use one lesson. An exact original estimate or a quarter length difference "
                   "over 14 days leaves the pair out of this comparison. A repeat alone cannot establish bias.")
    if details:
        with st.expander("Which lessons did I reuse?"):
            columns = ("Holding", "Figure", "Timing", "Lesson quarter", "Paired / linked", "Unchanged",
                       "Changed", "Closer / tie / farther", "Mean error saved")
            st.html(view._wrap(view._table("Results by original lesson", columns, reuse)))
            st.caption("Each row follows one verified lesson. Timing refers to the later forecasts. Only changed "
                       "amounts count toward the last two columns. A tie means two different estimates were equally "
                       "close. Lessons without a verified pair stay out of this view.")
            for note in lessons.values():
                st.text(note, width="stretch")
        with st.expander("Inspect revisions and source filings"):
            columns = ("Holding", "Figure", "Timing", "End", "Lesson quarter", "Move vs result",
                       "Lesson estimate", "Repeated by", "Earlier", "Locked", "Reported", "Error saved")
            st.html(view._wrap(view._table("Individual forecast revisions", columns, details)))
            with st.container(horizontal=True):
                for (ticker, end), url in sources.items():
                    st.link_button(f"{ticker} · 10-Q ended {end}", url, key=f"hp-revision-{ticker}-{end}")


def _range_history(st, groups):
    if not groups:
        return
    rows = []
    for (ticker, _cik, basis, timing), closed in sorted(groups.items()):
        matched = [(entry, value) for entry, value in closed if value is not None]
        counts = width = outside = "—"
        if matched:
            distances = [entry.range_distance(value) for entry, value in matched]
            misses = [abs(d) for d in distances if d]
            counts = f"{sum(d < 0 for d in distances)} / {distances.count(0)} / {sum(d > 0 for d in distances)}"
            spans = [Decimal(e.high_usd) - Decimal(e.low_usd) for e, _ in matched]
            width = f"{sum(spans) / len(spans):,.2f}"
            if misses:
                outside = f"{sum(misses) / len(misses):,.2f}"
        rows.append((ticker, _BASES[basis], timing, f"{len(matched)} of {len(closed)}", counts, width, outside))
    st.markdown("**My forecast ranges**")
    st.caption("Only closed quarters with a locked range count. Width averages the high minus the low for matched "
               "quarters. Wider ranges can include more outcomes. The average miss measures distance to the nearest "
               "endpoint only when the result fell outside. A dash means no eligible observations.")
    columns = ("Holding", "Figure", "Timing", "Matched / closed", "Below / inside / above",
               "Avg width · USD", "Avg miss outside · USD")
    st.html(view._wrap(view._table("My forecast ranges", columns, rows)))


def _condition_reading(entry, amount, *, scenario=False):
    band = "No range"
    if entry.low_usd:
        band = "Below" if amount < Decimal(entry.low_usd) else "Above" if amount > Decimal(entry.high_usd) else "Inside"
    test = {True: "Met", False: "Not met", None: "No rule"}[entry.test_result(amount)]
    # A cent-sized earlier estimate can make a scaled replay exceed the default 28 digits.
    with localcontext() as ctx:
        ctx.prec = 60
        dollars = ("≈" + view.money(amount) if scenario and amount != round(amount, 2)
                   else view.exact_usd(amount))
        return f"{dollars} · {band} · {test}"


def render_income_cases(st, bridges):
    rows = []
    for bridge in bridges:
        entry = bridge.income.entry
        if not (entry.low_usd or entry.review_when):
            continue
        scope = f"{entry.ticker} · {entry.end} · {bridge.income.label}"
        rules = " · ".join(filter(None, (entry.range_label, _review_rule(entry))))
        rows.append((scope, rules, *bridge.income_cases()))
    if not rows:
        return
    fields = ("Quarter", "Locked income test", "Reported sales only", "Reported margin only", "10-Q · actual")
    title = "Income tests at reported sales or margin"
    st.html(view._wrap("<details><summary>Could sales or margin alone have put income outside my expectations?</summary>"
                       + view._table(title, fields, rows)
                       + "<small>Use reported sales at your implied margin, then your sales estimate at the "
                       "reported margin. Read the two scenarios separately. Only actual income scores the forecast. "
                       "Each cell shows income, range position and whether the review condition was met. "
                       "Tests use unrounded amounts. ≈ marks rounding to cents.</small></details>"))


def _next_condition_rows(periods, current, choices):
    """Keep every closed forecast in fiscal order before testing adjacent pairs for eligibility."""
    for (ticker, cik, basis, timing), entries in sorted(periods.items()):
        if len(entries) < 2 or not current((ticker, cik)):
            continue
        ordered = sorted(entries, key=lambda item: item[0].end)
        for (old, prior), (new, later) in pairwise(ordered):
            if (not prior or not later or not old.low_usd or not old.review_when
                    or not (new.low_usd or new.review_when) or not _comparable_sequence(old, new)
                    or prior.accepted_at >= _utc_timestamp(new.saved_at)):
                continue
            result = prior.figures[basis]
            if not old.range_distance(result) or old.test_result(result):
                continue
            gap = result - Decimal(old.usd)
            replay = Decimal(new.usd) + gap
            scaled = None if basis in _INCOME else scaled_revenue_amount(Decimal(new.usd), Decimal(old.usd), result)
            if not (new.low_usd and new.review_when):
                quarter = f"{ticker} · {new.end}"
                choices[f"{quarter} · {_BASES[basis]} · Next forecast"] = quarter
            yield (ticker, _BASES[basis], timing, old.end, view.exact_usd(gap, signed=True), new.end, _review_rule(new),
                   _condition_reading(new, replay), _condition_reading(new, scaled) if scaled is not None else "—",
                   _condition_reading(new, later.figures[basis]))


def _condition_history(st, periods, selection, current):
    """Score each quarter with its own rule before replaying unflagged misses."""
    groups, choices = {}, {}
    for key, entries in periods.items():
        ticker, cik, basis, _ = key
        for entry, quarter in entries:
            if not (entry.low_usd and entry.review_when):
                continue
            counts = groups.setdefault((*key, entry.review_when), Counter())
            if not quarter or not current((ticker, cik)):
                counts[None] += 1
                continue
            value = quarter.figures[basis]
            outside = bool(entry.range_distance(value))
            hit = entry.test_result(value)
            counts[outside, hit] += 1
            label = f"{ticker} · {entry.end}"
            band, test = ("Outside" if outside else "Inside"), ("Met" if hit else "Unmet")
            choices[f"{label} · {_BASES[basis]} · {band} · {test}"] = label
    if not groups:
        return
    rows = []
    for (ticker, _, basis, timing, side), counts in sorted(groups.items()):
        matched = counts.total() - counts[None]
        results = [f"{counts[b, True]} / {counts[b, False]}" if matched else "—"
                   for b in (True, False)]
        rows.append((ticker, _BASES[basis], timing, side, *results, counts[None]))
    with st.expander("Did my review conditions flag range misses?"):
        columns = ("Holding", "Figure", "Timing", "Condition", "Outside · met / unmet", "Inside · met / unmet", "Held")
        st.html(view._wrap(view._table("Review conditions against filed results", columns, rows)))
        st.caption("Each closed forecast uses its own saved range and threshold. Range endpoints count as inside. "
                   "An amount equal to the threshold leaves the condition unmet. Held quarters need a current "
                   "filing check and a matching result. A one-sided rule may intentionally ignore some misses.")
        if not choices:
            return
        if follow_up := list(_next_condition_rows(periods, current, choices)):
            title = "Next forecast after an unflagged range miss"
            st.markdown(f"**{title}**")
            scaled = any(row[-2] != "—" for row in follow_up)
            columns = ("Holding", "Figure", "Timing", "Missed quarter", "Point error", "Next quarter",
                       "Next rule", "Same USD error", *(("Same % error",) if scaled else ()), "Next filing · actual")
            if not scaled:
                follow_up = [(*row[:-2], row[-1]) for row in follow_up]
            st.html(view._wrap(view._table(title, columns, follow_up)))
            st.caption("The first 10-Q was accepted before the next lock. Same USD error adds the earlier "
                       "point error to the next estimate. Only the final column uses the next filed result. "
                       "Saved quarters may be nonconsecutive.")
            if scaled:
                st.caption("Same % error multiplies the next revenue estimate by earlier reported sales divided "
                           "by the earlier estimate. Both estimates must be positive and reported sales nonnegative. "
                           "The test uses the hypothetical amount rounded to cents.")
        picker = "hp-condition-" + selection

        def open_quarter():
            if label := choices.get(st.session_state.get(picker)):
                st.session_state[selection] = label

        st.selectbox("Inspect a review condition", sorted(choices), key=picker, index=None,
                     placeholder="Choose a saved result", on_change=open_quarter)


def _comparable_estimates(entries, key, start, basis, as_of):
    before = as_of.date() < start
    rows = [e for e in entries if (e.ticker, e.sec_cik) == key and e.basis == basis
            and _iso_date(e.end) < min(start, as_of.date())
            and (_utc_timestamp(e.saved_at).date() < _iso_date(e.start)) == before]
    return sorted(rows, key=lambda e: e.end, reverse=True)


def _error_replay(issuer, entries, draft, snapshot, inventory, cutoff, *, quarters=None):
    """Keep held results in the window and bind revenue scenarios to each original estimate."""
    if not (draft.low_usd or draft.review_when) or not snapshot or not inventory:
        return ()
    key = issuer.ticker, issuer.sec_cik
    if (draft.ticker, draft.sec_cik) != key:
        return ()
    start = _iso_date(draft.start)
    end = _iso_date(draft.end)
    recent = _comparable_estimates(entries, key, start, draft.basis, cutoff)[:4]
    quarters = {} if quarters is None else quarters
    cases = []
    for entry in recent:
        if not similar_quarter_length(entry, start, end):
            continue
        _, gap = _assessment(entry, issuer, snapshot, inventory, cutoff, quarters=quarters)
        if gap is not None:
            quarter = quarters[(*key, entry.end)][0]
            sales = Decimal(entry.usd) if entry.basis not in _INCOME else None
            miss = None
            if draft.review_when and draft.low_usd and entry.review_when and entry.low_usd:
                value = quarter.figures[entry.basis]
                if distance := entry.range_distance(value):
                    miss = value, distance, entry.review_when, Decimal(entry.review_usd), entry.test_result(value)
            cases.append((entry.end, gap, quarter.period.accession, quarter.period.source_url,
                          quarter.accepted_at, sales, miss))
    if not cases:
        return ()
    amounts = (draft.usd, draft.low_usd, draft.high_usd, draft.review_usd)
    inputs = draft.review_when, tuple(Decimal(v) if v else None for v in amounts)
    return inputs, len(recent), tuple(cases)


def _recent_revisions(st, recent, reported, resolve):
    """Use the displayed periods, including held outcomes in the denominator for each direction."""
    sources, rows, repeats = {}, [], {}
    grouped = {"Raised": [], "Lowered": []}
    for row in recent:
        if not row.before_lesson_usd:
            continue
        revision = ForecastRevision(Decimal(row.before_lesson_usd), Decimal(row.usd))
        if revision.direction not in grouped:
            continue
        source = resolve(row) if row.end in reported else None
        if source:
            sources[row.end] = source
            _lesson_repeat(repeats, source[0], MatchedEstimate(row, reported[row.end]), revision)
        grouped[revision.direction].append((revision, reported[row.end] if source else None))
    for direction, group in grouped.items():
        if not group:
            continue
        pairs, crossed = [], 0
        for revision, result in group:
            if result is not None:
                pairs.append((abs(result - revision.earlier), abs(result - revision.updated)))
                crossed += revision.path(result) == "crossed"
        _, _, mean, counts = _paired_errors(pairs)
        rows.append((direction, f"{len(pairs)} of {len(group)}", counts, crossed if pairs else "—", mean))
    if rows:
        columns = ("Revision", "Verified", "Closer / tie / farther", "Crossed result", "Mean error saved")
        st.html(view._wrap(view._table("Recent revisions by direction", columns, rows)))
        st.caption("Only changed estimates with a recorded lesson enter this comparison. Both amounts were "
                   "recorded at lock. A revision can cross the result and still reduce error. "
                   "A positive saving means the revision was closer. Unverified pairs stay out of the figures.")
        for side, count, before, locked, closer in _lesson_counts(repeats):
            st.caption(f"{side} again after a lesson · Earlier amounts {before} of {count} · "
                       f"Locked estimates {locked} of {count} · Closer but still {side.lower()} · {closer}")
    return sources


def _income_pair(income, entries, quarter, cutoff):
    """Match the exact issuer, period and before/during timing, with both amounts verified independently."""
    if not quarter or income.basis not in _INCOME or not quarter.matches(income):
        return None
    start = _iso_date(income.start)
    locked = _utc_timestamp(income.saved_at)
    sales = [e for e in entries if e.basis not in _INCOME and quarter.matches(e)
             and _utc_timestamp(e.saved_at) <= cutoff
             and (_utc_timestamp(e.saved_at).date() < start) == (locked.date() < start)]
    if len(sales) != 1 or locked > cutoff or quarter.conflict_message([income, *sales]):
        return None
    figures = tuple(MatchedEstimate(e, quarter.figures[e.basis]) for e in (*sales, income))
    bridge = ExpectationReview(income.end, figures=figures).income_bridge()
    return (sales[0], bridge) if bridge else None


def _recent_income_effects(st, recent, entries, quarters, cutoff, reported):
    if recent[0].basis not in _INCOME:
        return ()
    pairs = [_income_pair(e, entries, quarters[e.ticker, e.sec_cik, e.end][0], cutoff)
             if e.end in reported else None for e in recent]
    if not any(pairs):
        return ()
    rows = []
    for entry, pair in zip(recent, pairs, strict=True):
        if not pair:
            rows.append((entry.end, "No verified pair", *("—",) * 5))
            continue
        sales, bridge = pair
        amounts = bridge.revenue_effect, bridge.margin_effect, bridge.income.difference
        rows.append((entry.end, _BASES[sales.basis], view.pct(bridge.estimated_margin, signed=False),
                     view.pct(bridge.reported_margin, signed=False),
                     *(view.exact_usd(value, signed=True) for value in amounts)))
    columns = ("Quarter end", "Sales basis", "Implied margin", "Reported margin", "Revenue effect",
               "Margin effect", "Income gap")
    st.html(view._wrap(view._table("Revenue and margin effects on past income estimates", columns, rows)))
    count = sum(bool(pair) for pair in pairs)
    st.caption(f"{count} of {len(pairs)} income estimates paired with revenue. Both estimates must be locked "
               "before the quarter or both during it. The revenue effect uses your implied margin. "
               "The margin effect includes rounding. The filing can help explain why margins changed.")
    render_income_cases(st, (pair[1] for pair in pairs if pair))
    if len(pairs) >= 2 and pairs[0] and pairs[1] and _comparable_sequence(recent[1], recent[0]):
        (first, left), (second, right) = pairs[:2]
        driver = left.larger_effect()
        if (driver and driver == right.larger_effect() and first.basis == second.basis
                and (left.income.difference > 0) == (right.income.difference > 0)):
            direction = "shortfall" if left.income.difference < 0 else "upside"
            question = ("What evidence supports the margin in your next estimate?" if driver == "Margin" else
                        "What evidence supports the sales level in your next estimate?")
            st.markdown(f"**{driver} accounted for the larger {direction} in both {second.end} and {first.end}.** "
                        + question)
    return pairs


def lesson_directions(previous, current):
    """Compare two checked locks, independent of any recalled draft amount."""
    old, new = previous.entry, current.entry
    if ((old.ticker, old.sec_cik, old.basis) != (new.ticker, new.sec_cik, new.basis)
            or not _comparable_sequence(old, new)
            or (_utc_timestamp(old.saved_at).date() < _iso_date(old.start))
            != (_utc_timestamp(new.saved_at).date() < _iso_date(new.start))):
        return None

    def side(gap):
        return "Too high" if gap < 0 else "Too low" if gap > 0 else "Matched"

    return side(previous.difference), side(current.difference)


def _draft_lesson_history(st, lesson, recent, reported, resolve):
    """A change to the reasoning or review rule need not move the estimate."""
    linked = [e for e in recent if lesson and e.lesson_ref == lesson]
    sources, rows, repeated = {}, [], 0
    for entry in linked:
        source = resolve(entry) if entry.end in reported else None
        if not source:
            continue
        previous, _ = source
        current = MatchedEstimate(entry, reported[entry.end])
        sides = lesson_directions(previous, current)
        if not sides:
            continue
        original, later = sides
        repeated += original == later
        rule = _review_rule(previous.entry)
        quarter = previous.entry.end
        sources[entry.end] = source
        change = (ForecastRevision(Decimal(entry.before_lesson_usd), current.target).direction
                  if entry.before_lesson_usd else "No earlier amount")
        rows.append((entry.end, change, later, _review_rule(entry), _rule_replay(previous.entry, entry, current.reported),
                     _condition_reading(entry, current.reported)))
    if linked and not rows:
        st.caption(f"This lesson · 0 of {len(linked)} linked forecasts verified and comparable. "
                   "Check the original filings, lesson and quarter lengths before drawing conclusions.")
    if rows:
        columns = ("Quarter end", "Amount", "My estimate", "Review rule", "Rule change · Both on filed amount",
                   "Filed · Range · Rule")
        st.html(view._wrap(view._table("How I used this lesson", columns, rows)))
        note = f"{quarter} lesson · {original} · {rule}. "
        if original != "Matched":
            note += f"{original} again in {repeated} of {len(rows)}. "
        st.caption(note + f"{len(rows)} of {len(linked)} linked forecasts verified and comparable. "
                   "The arrow compares the lesson quarter’s rule with the later rule, both applied to the later "
                   "filed amount. A repeated miss does not explain its cause.")
    return sources


def _recent_lesson_use(st, lesson, recent, sources, reported, year_ago, directions):
    """Review only changes linked to the exact lesson now available to the owner."""
    linked = [e for e in recent if lesson and e.lesson_ref == lesson and e.before_lesson_usd
              and Decimal(e.before_lesson_usd) != Decimal(e.usd)]
    if not linked:
        return ()
    improved, both, evidence = [], [], []
    for entry in linked:
        if entry.end not in sources:
            continue
        figure = MatchedEstimate(entry, reported[entry.end])
        improved.append(figure.error_saved(Decimal(entry.before_lesson_usd)) > 0)
        prior = year_ago(entry)
        if prior:
            both.append(improved[-1] and figure.error_saved(prior.figures[entry.basis]) > 0)
            if (entry.end, "YoY") not in directions:
                evidence.append((entry.end, prior))
    message = f"This lesson · Verified revisions {len(improved)} of {len(linked)}"
    if improved:
        message += f" · {sum(improved)} closer than the earlier amount"
    st.caption(message)
    if both:
        st.caption(f"With a comparable 10-Q available at lock · {sum(both)} of {len(both)} closer than both "
                   "the earlier amount and last year’s figure. What would make this quarter different?")
        for end, prior in evidence:
            st.link_button(f"Earlier comparison · 10-Q ended {prior.period.end}", prior.period.source_url,
                           key="hp-draft-earlier-" + end)
    st.caption("Among the four most recent comparable forecasts, only changed amounts count. "
               "The earlier amount was recalled at lock. These results cannot establish the lesson’s effect.")
    return evidence


def _recent_prediction(st, entry, reported, prior, *, sequential=False):
    before = prior.figures[entry.basis]
    reasoning = sequential_reasoning if sequential else year_ago_reasoning
    predictions = sequential_predictions if sequential else annual_predictions
    st.text(reasoning(entry, before, reported=reported), width="stretch")
    expected, _ = predictions(entry)
    if expected and expected != dollar_direction(before, reported):
        if entry.low_usd and not entry.range_distance(reported):
            st.caption("Inside the range, but the stated direction did not hold. "
                       "Which outcome would challenge the next assumption?")
        if entry.test_result(reported) is False:
            st.caption("This result did not trigger your review condition. Would you want to revisit a similar miss?")
    label = "Sequential check" if sequential else "Direction check"
    st.link_button(f"{label} · 10-Q ended {prior.period.end}", prior.period.source_url,
                   key=f"hp-draft-direction-{entry.end}-{prior.period.end}")
    return _prior_receipt(prior, [entry], predictions=predictions)


def _draft_feedback(st, issuer, entries, snapshot, inventory, cutoff, start, end, basis, quarters, check, root, lesson,
                    firsts=()):
    key = issuer.ticker, issuer.sec_cik
    recent = _comparable_estimates(entries, key, start, basis, cutoff)[:4]
    if not recent or not inventory:
        return None, (), {}
    # Choose entered periods before checking the results. A held quarter breaks a run of misses.
    results = [_assessment(row, issuer, snapshot, inventory, cutoff, quarters=quarters)
               if similar_quarter_length(row, start, end) else ("Quarter length differs by more than 14 days.", None)
               for row in recent]
    gaps = [gap for _, gap in results]
    count = sum(gap is not None for gap in gaps)
    timing = "before" if cutoff.date() < start else "during"
    title = f"Recent estimates · {issuer.ticker} · {_BASES[basis]} · {count} of {len(recent)} verified"

    @functools.cache
    def prior_lesson(row):
        return _lesson_at_lock(row, issuer, entries, snapshot, inventory, cutoff, root)

    def resolve(row):
        if prior := prior_lesson(row):
            return prior[0], prior[2]

    repeat = None
    if (len(gaps) >= 2 and all(gaps[:2]) and (gaps[0] > 0) == (gaps[1] > 0)
            and _comparable_sequence(recent[1], recent[0])):
        direction = "low" if gaps[0] > 0 else "high"
        st.markdown(f"**Your last two comparable estimates were too {direction}.** "
                    "What changed in the business or in your assumptions this time?")
        old, new = recent[1], recent[0]
        prior = quarters[(*key, old.end)][0]
        first = MatchedEstimate(old, prior.figures[basis])
        source = resolve(new) if new.lesson_ref else None
        repeat = prior.accepted_at, source
        note, reasoning = _repeat_lesson(first, new, prior.accepted_at, source)
        st.caption(_repeat_context(old, new, prior.accepted_at, note))
        if reasoning:
            st.text(f"How I used the lesson · {reasoning}", width="stretch")
        if scale := _miss_scale(recent[1], gaps[1], recent[0], gaps[0]):
            st.caption(scale)
        if replay := _range_replay(old, gaps[1], new, gaps[0], prior.accepted_at):
            st.caption(replay)

    @functools.cache
    def year_ago(entry):
        return prior_year_estimate_basis(issuer, [entry], snapshot, inventory, cutoff)

    directions = {}
    with st.expander(title):
        st.caption(f"Up to four earlier periods you estimated {timing} the quarter. "
                   "Difference is reported minus estimated USD. These periods may have gaps.")
        reported = {row.end: quarters[(*key, row.end)][0].figures[basis]
                    for row, gap in zip(recent, gaps, strict=True) if gap is not None}
        if check:
            confidence.recall(st, [(row, reported.get(row.end)) for row in recent])
        sources = _recent_revisions(st, recent, reported, resolve)
        sources.update(_draft_lesson_history(st, lesson, recent, reported, resolve))
        pairs = _recent_income_effects(st, recent, entries, quarters, cutoff, reported)
        for row, (detail, gap) in zip(recent, results, strict=True):
            st.markdown(f"**{row.start} to {row.end}** · Estimated USD {Decimal(row.usd):,f}")
            st.markdown(detail, unsafe_allow_html=True)
            if gap is not None:
                st.caption(f"Absolute error · USD {abs(gap):,f}")
            if row.reason:
                st.text(f"Original assumption · {row.reason}", width="stretch")
            if gap is not None:
                prior = year_ago(row) if any(annual_predictions(row)) else None
                adjacent = (prior_quarter_estimate_basis(issuer, row, snapshot, inventory, cutoff)
                            if any(sequential_predictions(row)) else None)
                if row.alternative and (prior or adjacent):
                    st.text(f"Original alternative · {row.alternative}", width="stretch")
                if prior:
                    directions[row.end, "YoY"] = _recent_prediction(st, row, reported[row.end], prior)
                if adjacent:
                    directions[row.end, "QoQ"] = _recent_prediction(st, row, reported[row.end], adjacent,
                                                                     sequential=True)
            if row.end in sources:
                previous, url = sources[row.end]
                source = _link(url, f"Lesson from {previous.entry.end} · 10-Q")
                amount = (f"Earlier amount · USD {Decimal(row.before_lesson_usd):,f}"
                          if row.before_lesson_usd else "No earlier amount recorded")
                st.markdown(f"{amount} · {source}", unsafe_allow_html=True)
                st.text(f"What I changed · {row.lesson_change}", width="stretch")
    comparisons = _recent_lesson_use(st, lesson, recent, sources, reported, year_ago, directions)
    lesson_uses = ()
    if lesson and firsts:
        from src.holdings_first_estimates import draft_lessons
        lesson_uses = draft_lessons(st, firsts, recent, lesson, reported, quarters, prior_lesson)
    # Reuse the verified reports from this render. Guidance additionally needs a current filing check.
    history = []
    if check and (directions or basis not in _INCOME or any(e.measure_ref for e in recent)):
        from src.holding_disclosures import original_period_filing
        from src.holdings_guidance import _checked_inventory
        checked = _checked_inventory(issuer, inventory, check, cutoff)
        if checked:
            for entry, gap in zip(recent, gaps, strict=True):
                if gap is not None:
                    report, _ = quarters[(*key, entry.end)]
                    anchor = original_period_filing(checked, entry.end)
                    if anchor and anchor["form"] == "10-Q" and anchor["accession"] == report.period.accession:
                        history.append((entry, report))
    # Bind the next submission to the comparisons the owner actually saw.
    scope = timing, recent, results, sources, pairs, repeat, comparisons, directions, lesson_uses, [
        entry.end for entry, _ in history]
    from src.holdings_forecast_challenge import alternatives
    return sha256(repr(scope).encode()).hexdigest(), history, alternatives(history, directions)


def _history(st, active, holdings, snapshots, inventories, cutoff, version, focus, incomplete, project_root, quarters,
             confirmed, profile, checks, coverage, firsts=()):
    groups = {(r.ticker, r.sec_cik, r.end): f"{r.ticker} · {r.end}" for r in reversed(active)}
    selection = "hp-expectation-history-" + version
    if focus:
        st.session_state[selection] = groups[focus]
    label = st.selectbox("Saved expectations", ["All held quarters", *groups.values()], key=selection)
    closed, ranges, revisions, details, periods = {}, {}, {}, [], {}
    for row in reversed(active):
        key = row.ticker, row.sec_cik
        if label != "All held quarters" and groups[(*key, row.end)] != label:
            continue
        result, gap = _assessment(row, holdings[key], snapshots.get(key), inventories.get(key), cutoff,
                                  incomplete=key in incomplete, quarters=quarters)
        saved = _utc_timestamp(row.saved_at)
        timing = "Before" if saved.date() < _iso_date(row.start) else "During"
        quarter = quarters[(*key, row.end)][0] if gap is not None else None
        if label == "All held quarters" and saved <= cutoff and _iso_date(row.end) < cutoff.date():
            group = (*key, row.basis, timing)
            closed.setdefault(group, {})[row.end] = gap
            periods.setdefault(group, []).append((row, quarter))
            if row.lesson_ref:
                revisions.setdefault(group, []).append((row, quarter))
            if row.low_usd:
                reported = quarter.figures[row.basis] if quarter else None
                ranges.setdefault(group, []).append((row, reported))
        details.append((row, timing, result, quarter))
    reviews = {}
    if confirmed and profile:
        from src.holdings_estimate_outcomes import history_reviews
        reviews = history_reviews(st, details, holdings, snapshots, inventories, checks, coverage, project_root, cutoff,
                                  selection=selection if label == "All held quarters" else None)
        if reviews:
            from src.holdings_operating_test import render_operating_replay
            render_operating_replay(st, ((figure, test) for figure, _, _, test in reviews.values()))

    @functools.cache
    def current(key):
        return key not in incomplete and bool(_current_inventory(
            key, inventories.get(key), cutoff, checks=checks, coverage=coverage))

    @functools.cache
    def resolve(row):
        key = row.ticker, row.sec_cik
        return _lesson_at_lock(row, holdings[key], active, snapshots.get(key), inventories.get(key),
                               cutoff, project_root)

    if confirmed and profile and not profile.unmatched:
        from src.holdings_forecast_feedback import render as render_consistency
        from src.holdings_prior_measures import history as measure_history
        if label == "All held quarters":
            from src.holdings_reason_history import render as recall_reasons
            recall_reasons(st, details, _BASES, current, cutoff, selection)
        render_consistency(st, project_root, profile, active, details, cutoff, current, version)
        measure_history(st, project_root, profile, details, inventories, current, cutoff)
    if firsts:
        from src.holdings_first_estimates import feedback
        feedback(st, firsts, details, holdings, snapshots, inventories, cutoff, current,
                 all_periods=label == "All held quarters", resolve=resolve, project_root=project_root)
    _accuracy(st, closed)
    _repeat_history(st, periods, selection, current, resolve)
    baselines = _baseline_history(st, closed, details, holdings, snapshots, inventories, cutoff)
    _revision_history(st, revisions, baselines, current, resolve)
    if confirmed:
        from src.holdings_filing_feedback import FilingOutcome, render_filing_feedback
        outcomes = (FilingOutcome(row, q.figures[row.basis], q.period, q.accepted_at)
                    if q and current(q.identity) and q.matches(row) else FilingOutcome(row)
                    for row, _, _, q in details if row.filing_review_ref)
        render_filing_feedback(st, outcomes, project_root, cutoff)
    _range_history(st, ranges)
    confidence.history(st, ranges, _BASES, current)
    if confirmed and profile and profile.confirmed and not profile.unmatched:
        from src.holdings_range_pairs import render as compare_pairs
        compare_pairs(st, periods, _BASES, current, selection)
    _condition_history(st, periods, selection, current)
    st.caption("Difference is reported minus expected USD. Percentages require a positive expectation.")
    cache = {}
    operating = None
    for row, timing, result, quarter in details:
        st.markdown(f"**{row.ticker} · {_BASES[row.basis]} · USD {Decimal(row.usd):,f}**"
                    f" · {row.start} to {row.end} · {timing} the quarter · Saved {row.saved_at[:19].replace('T', ' ')} UTC")
        if row.low_usd:
            st.caption(row.range_label)
        if row.review_when and _utc_timestamp(row.saved_at) <= cutoff:
            amount = quarter.figures[row.basis] if quarter else None
            accepted = quarter.accepted_at if quarter and row.review_by and current((row.ticker, row.sec_cik)) else None
            st.caption(row.test_label(amount, today=cutoff.date(), accepted_at=accepted))
        st.markdown(result, unsafe_allow_html=True)
        if _utc_timestamp(row.saved_at) <= cutoff and (row.has_context or label != "All held quarters"):
            thesis = render_estimate_context(st, row, project_root, cache)
            selected = label != "All held quarters"
            if selected and row in reviews:
                from src.holdings_estimate_outcomes import render_estimate_outcome
                figure, anchor, evidence, test = reviews[row]
                if row.measure_ref:
                    from src.holdings_operating_test import render_operating_test
                    render_operating_test(st, figure, test)
                if thesis:
                    render_estimate_outcome(st, figure, thesis, anchor, profile=profile, evidence=evidence,
                                            inventory=inventories[row.ticker, row.sec_cik], project_root=project_root, now=cutoff,
                                            operating=test)
            elif row.measure_ref and confirmed:
                from src.holdings_measure_guidance import guidance_history, render_test
                if operating is None:
                    operating = guidance_history(st, project_root)[0] or ()
                render_test(st, row, operating)
            if (selected and confirmed and profile and row.thesis_ref and row not in reviews
                    and _iso_date(row.end) < cutoff.date()):
                st.caption("Check the current filing status and original 10-Q before assessing this forecast.")


def _calendar_target(root, request, profile, ids, rows, first, incomplete):
    from src import holdings_events as events
    sheet, event = request
    key = event.ticker, event.sec_cik
    if (not profile or profile.revision != sheet or key not in ids or key in incomplete
            or _iso_date(event.period) < first
            or any((r.ticker, r.sec_cik, r.end) == (*key, event.period) for r in rows)):
        return None
    try:
        current, _ = events.announcements(root)
    except (OSError, ValueError, RecursionError):
        return None
    return key if current.get(key) == event else None


def render_expectations(st, issuers, snapshots, *, today, inventories, profile_key, project_root, focus=None,
                        incomplete=(), checks=None, confirmed=False, profile=None, coverage=None, summaries=None,
                        watchlist=()):
    if not issuers or not positions_enabled(profile_key):
        return
    holdings = {(i.ticker, i.sec_cik): i for i in issuers}
    if focus:
        if focus[:2] not in holdings:
            st.warning("The requested issuer is no longer held. Reopen Financials to check current holdings.")
            return
        st.session_state["hp-expectations"] = True
    with st.expander("My quarterly expectations", key="hp-expectations", on_change="rerun") as panel:
        if not panel.open:
            return
        try:
            rows, revision = expectations(project_root)
        except (OSError, ValueError, RecursionError):
            st.warning("Saved expectations could not be verified. They have been left unchanged.")
            return
        ids = tuple(holdings)
        version = sha256(_json([ids, revision])).hexdigest()[:20]
        active = [r for r in rows if (r.ticker, r.sec_cik) in holdings]
        if focus:
            if not any((r.ticker, r.sec_cik, r.end) == focus for r in active):
                st.warning("The requested quarter is no longer available. Reopen Financials to check saved estimates.")
                return
            st.session_state["hp-expectation-issuer"] = focus[:2]
        if st.session_state.pop("hp-expectation-saved", None) == ids:
            st.success("Expectation saved privately on this Mac.")
        cutoff = min(_now(), datetime.combine(today, time.max, tzinfo=timezone.utc))
        quarters = {}
        first = max(today, _now().date()) + timedelta(days=1)
        request = st.session_state.pop("hp-calendar-draft", None)
        if request:
            target = _calendar_target(project_root, request, profile, ids, rows, first, incomplete)
            if not target or focus:
                st.warning("The calendar or forecast context changed. Reopen earnings exposure before preparing it.")
                return
            st.session_state["hp-expectation-issuer"] = target
        firsts, initial_case = (), None
        if confirmed and profile and profile.confirmed and not profile.unmatched:
            from src.holdings_first_estimates import feedback as first_feedback, prepare
            editing, firsts, initial_case = prepare(st, project_root, ids, profile, rows, revision, first, cutoff)
            if editing:
                return
            if firsts and not active:
                first_feedback(st, firsts, (), holdings, snapshots, inventories, cutoff, None, all_periods=True)
        if active:
            _history(st, active, holdings, snapshots, inventories, cutoff, version, focus, incomplete, project_root,
                     quarters, confirmed, profile, checks or {}, coverage or {}, firsts)
        st.caption("Record your own US GAAP estimate before the quarter's final calendar date in UTC. "
                   "Estimates made before and during a quarter are identified separately. Analyst consensus is "
                   "unavailable. Results require a direct 10-Q with identical dates and accounting basis. "
                   "Check the issuer’s fiscal calendar first. Annual filings cannot supply a fourth quarter.")
        periods = _entry_coverage(st, rows, ids, first)
        key = ((initial_case.ticker, initial_case.sec_cik) if initial_case else
               st.selectbox("Holding", ids, format_func=lambda item: item[0], key="hp-expectation-issuer"))
        reference, _ = _direct_quarter(holdings[key], None if key in incomplete else snapshots.get(key),
                                       inventories.get(key), cutoff)
        if reference and reference.figures:
            period = reference.period
            labels = " · ".join(f"{_BASES[name]} ({name})" for name in reference.figures)
            source = _link(period.source_url, f"Filed {period.filed}")
            st.markdown(f"**Latest saved 10-Q definitions · {key[0]}** · {period.start} to {period.end} · {source}"
                        f"  \n{labels}", unsafe_allow_html=True)
        else:
            st.caption("No verified 10-Q definition for this holding. Check the original filing before saving.")
        open_dates = {f"{items[0].start} to {end}": items[0] for end, items in sorted(periods[key].items())
                      if len(items) == 1}
        selected = (st.selectbox("Fiscal dates", ["Enter new dates", *open_dates])
                    if open_dates and not initial_case else None)
        existing = initial_case or open_dates.get(selected)
        bases = [b for b in _BASES if not existing or (b in _INCOME) != (existing.basis in _INCOME)]
        try:
            thesis_ref, thesis = _current_thesis(project_root, key, cutoff)
        except (OSError, ValueError, RecursionError):
            thesis_ref, thesis = "", None
            st.caption("Could not check the thesis in Notes. You can still save an estimate without a link.")
        period_key = ("first-" + initial_case.end) if initial_case else existing.end if existing else "new"
        draft = f"hp-expectation-{version}-{key[0]}-{key[1]}-{period_key}"
        if initial_case:
            basis = initial_case.basis
            st.markdown(f"**Final forecast · {key[0]} · {_BASES[basis]} · {existing.start} to {existing.end}**")
        else:
            basis = st.selectbox("US GAAP figure", bases, format_func=_BASES.get, key=draft + "-basis")
        if existing:
            start, end = _iso_date(existing.start), _iso_date(existing.end)
        else:
            left, right = st.columns(2)
            if request and key == target and draft + "-end" not in st.session_state:
                st.session_state[draft + "-end"] = _iso_date(request[1].period)
                st.caption("Period end from your earnings calendar. Verify the fiscal dates and choose the measure.")
            start = left.date_input("Quarter starts", value=None, min_value=first - timedelta(days=105),
                                    key=draft + "-start")
            end = right.date_input("Quarter ends", value=None, min_value=first, key=draft + "-end")
        lesson = lesson_context = feedback = kpi_review = kpi_context = None
        filing_review = None
        history = ()
        challenges = {}
        inventory = None if key in incomplete else _current_inventory(
            key, inventories.get(key), cutoff, coverage=coverage, checks=checks)
        ready = start and end and 70 <= (end - start).days <= 105 and end >= first
        judgment = None
        rule_context = None
        if ready and confirmed and profile:
            from src.holdings_filing_followups import render_draft_judgment
            from src.holdings_portfolio_test_ui import recall_lesson
            judgment = render_draft_judgment(st, project_root, profile, key, cutoff, start, end, basis)
            rule_context = dict(issuers=holdings, snapshots=snapshots, inventories=inventories,
                                checks=checks or {}, coverage=coverage or {}, incomplete=incomplete, now=cutoff)
            recall_lesson(st, project_root, profile, key, cutoff, start, end, basis, forecasts=active,
                          context=rule_context)
        if ready and not inventory and snapshots.get(key):
            st.caption("Refresh filings in Overview to use earlier results and lessons for this draft. "
                       "You can still record your own estimate.")
        if ready and inventory:
            from src.holdings_estimate_outcomes import render_previous_lesson
            check = (checks or {}).get(key)
            lesson_context = render_previous_lesson(st, holdings[key], active, snapshots.get(key), inventory,
                                                    root=project_root, cutoff=cutoff, start=start, end=end, basis=basis)
            lesson = lesson_context[0] if lesson_context else None
            feedback, history, challenges = _draft_feedback(
                st, holdings[key], active, snapshots.get(key), inventory, cutoff, start, end, basis,
                quarters, check, project_root, lesson, firsts)
            if confirmed and profile and coverage and check:
                from src.holdings_hypothesis_ui import render_draft_review, render_filing_lesson
                from src.holdings_kpi_review import render_draft_kpi
                if summaries:
                    filing_review = render_filing_lesson(st, project_root, profile, key, summaries, watchlist,
                                                         cutoff, start, end, _BASES[basis])
                    kpi_review = render_draft_review(st, project_root, profile, holdings[key], summaries, snapshots,
                                                     inventories, checks, coverage, cutoff, start, end, _BASES[basis])
                if kpi_review is None:
                    kpi_review = render_draft_kpi(st, project_root, profile, holdings[key], snapshots.get(key), inventory,
                                                  check, coverage.get(key), cutoff, start, end, _BASES[basis], thesis)
                if kpi_review:
                    stored = st.session_state.get("personal-sec-filings:local")
                    monitor = stored[2][1] if stored and len(stored) == 3 and stored[2] else None
                    kpi_context = kpi_review[1], monitor, profile.revision, thesis_ref
        # Let the first date selection complete an empty form. Replacing either selected
        # date must discard pending fields, including a submit arriving in this rerun.
        previous, old_start, old_end, revision_id = st.session_state.get(
            "hp-expectation-draft-period", (None, None, None, 0))
        if previous == draft and ((old_start and start != old_start) or (old_end and end != old_end)):
            revision_id += 1
            st.caption("Quarter dates changed. Enter the estimate and reasoning for the new period.")
        st.session_state["hp-expectation-draft-period"] = draft, start, end, revision_id
        preview = None
        form = f"{draft}-form-{basis}-{thesis_ref}-{revision_id}"
        scope = form, start, end
        old_scope, old_review = st.session_state.get("hp-draft-kpi-review", (None, None))
        review_key = (kpi_review[0], kpi_context) if kpi_review else None
        review_changed = old_scope == scope and old_review and old_review != review_key
        st.session_state["hp-draft-kpi-review"] = scope, review_key
        prior_scope, old_filing = st.session_state.get("hp-draft-filing-review", (None, None))
        filing_key = (filing_review[0] if filing_review else None, judgment) if filing_review or judgment else None
        filing_changed = prior_scope == scope and old_filing and old_filing != filing_key
        st.session_state["hp-draft-filing-review"] = scope, filing_key
        from src.holdings_measure_guidance import draft_targets, select_test
        targets = draft_targets(st, project_root, key, start, end, cutoff) if confirmed and start and end else {}
        prior_targets = st.session_state.get("hp-estimate-targets")
        options = scope, tuple(targets)
        targets_changed = prior_targets and prior_targets[0] == scope and prior_targets != options
        st.session_state["hp-estimate-targets"] = options
        preview_key = "hp-expectation-guidance-preview"
        prior_scope, receipt = st.session_state.get(preview_key, (None, None))
        if prior_scope != scope:
            st.session_state.pop(preview_key, None)
            receipt = None
        if targets_changed:
            # Streamlit may clear a selection when the available targets change.
            # Keep requiring a fresh preview even across unrelated reruns.
            receipt = _GuidancePreview(None, "unverified")
            st.session_state[preview_key] = scope, receipt
        old_form, old_lesson = st.session_state.get("hp-expectation-lesson", (None, None))
        st.session_state["hp-expectation-lesson"] = form, lesson_context
        old_feedback = st.session_state.get("hp-expectation-feedback")
        st.session_state["hp-expectation-feedback"] = feedback
        feedback_changed = (old_form == form and (start, end) == (old_start, old_end) and old_feedback != feedback)
        changed = old_form == form and old_lesson != lesson_context
        if changed:
            st.caption("Earlier assessment evidence changed. Recheck the lesson and any opposing judgment.")
        pair_options = {}
        if rule_context and inventory and summaries and watchlist:
            from src.holdings_pair_draft import options as pair_choices
            pair_options = pair_choices(project_root, profile, summaries, key, basis, rule_context)
        with st.form(form, enter_to_submit=False):
            amount = st.text_input("My expectation in full USD", max_chars=20,
                                   help="Enter dollars without commas or symbols. Use a minus sign for a loss.").strip()
            reason = st.text_input("What has to be true for this estimate? (optional)", max_chars=320,
                                   help="With a comparable 10-Q, preview a statement such as “Revenue will rise YoY.” "
                                        "or “Net income will fall QoQ.” against your estimate.").strip()
            alternative = st.text_input("What else could explain the result? (optional)", max_chars=320).strip()
            pair_label = st.selectbox("Compare a previous pair warning (optional)", list(pair_options), index=None,
                                      key=form+"-pair") if pair_options else None
            pair = pair_options.get(pair_label)
            compare_others = bool(rule_context and any(
                r.sec_cik != key[1] and r.basis == basis and (r.reason or r.alternative) for r in active
            ) and st.checkbox("Find similar reasoning at other holdings before I lock", key=form+"-others"))
            measure_ref, measure_rule = select_test(st, targets, form)
            measure = dict(measure_ref=measure_ref, measure_rule=measure_rule)
            filing = {}
            use_filing = False
            effect = before_review = ""
            if filing_review:
                key_prefix = f"{form}-filing-{filing_review[0]}"
                with st.expander("Record how the filing review influenced this forecast"):
                    use_filing = st.checkbox("Link this filing review to my forecast", key=key_prefix)
                    st.caption("Optional. Describe what changed or stayed the same. Only enter an earlier estimate "
                               "if you made one. Both amounts are recorded now. Linked forecasts require version 7 "
                               "support to reopen.")
                    effect = st.text_input("How did the filing review affect this forecast?",
                                           max_chars=320, key=key_prefix + "-change").strip()
                    before_review = st.text_input("My estimate before the filing review in full USD (optional)",
                                                  max_chars=20, key=key_prefix + "-before").strip()
                if use_filing:
                    filing = dict(filing_review_ref=filing_review[1].reference, filing_change=effect,
                                  before_review_usd=before_review)
            change = initial = ""
            if lesson:
                with st.expander("Record how I used the earlier lesson"):
                    st.caption("Leave both blank if you didn't use this lesson. Enter an earlier estimate only "
                               "if you made one. Both values are recorded together when you lock the forecast.")
                    change = st.text_input("How did the earlier lesson change my reasoning? (optional)",
                                           max_chars=320, key=f"{form}-{lesson}-change").strip()
                    initial = st.text_input("My estimate before this change in full USD (optional)",
                                            max_chars=20, key=f"{form}-{lesson}-initial").strip()
            with st.expander("What result would make me revisit this assumption?"):
                st.caption("Optional for this quarter only. Equality does not trigger a review. The test is separate "
                           "from your forecast range and current KPI settings. Saving a test requires version 5 "
                           "support to reopen estimates. A review date adds no notifications.")
                left, right = st.columns(2)
                condition = left.selectbox("Revisit if reported amount is", ("Off", "Below", "Above"))
                threshold = right.text_input("Review threshold in full USD", max_chars=20).strip()
                by = st.date_input("Review by (optional)", value=None, min_value=first)
                test = dict(review_when="" if condition == "Off" else condition, review_usd=threshold,
                            review_by=by.isoformat() if by else "")
                calibrate = bool(rule_context and active and st.checkbox(
                    "Replay this rule against my reviewed business challenges", key=form+"-calibrate"))
            with st.expander("Add an expected range (optional)"):
                st.caption("Enter both endpoints in full USD. The matching 10-Q tests this range. "
                           "A result exactly on either endpoint counts as within range. "
                           "Saving a range requires version 3 support to reopen these estimates.")
                left, right = st.columns(2)
                low = left.text_input("Lowest expected USD", max_chars=20).strip()
                high = right.text_input("Highest expected USD", max_chars=20).strip()
                chance = st.text_input(
                    "Chance the reported amount falls inside my range (%)", max_chars=3,
                    help="Optional whole percent from 0 to 100. Locking confidence requires version 8 support "
                         "to reopen these estimates. Leave blank to skip scoring.").strip()
            link = False
            if thesis:
                st.text(f"Current thesis · {thesis.recorded_at} · {thesis.summary}", width="stretch")
                link = st.checkbox("Link this thesis revision to my estimate")
                if rule_context:
                    st.caption("Preview also checks a matching thesis warning against your range and review rule. "
                               "You can compare without linking this revision.")
            from src.holdings_forecast_challenge import ask_on_preview
            picked, ask = ask_on_preview(st, challenges, scope)
            challenge = (tuple(challenges), reason, alternative) if challenges else ()
            st.caption("Saving locks this entry on this Mac. One revenue and one income estimate per issuer and "
                       "quarter end. The Mac clock records the save time in UTC.")
            save = st.form_submit_button("Save my expectation")
            inspect = st.form_submit_button("Preview before locking")
            if save or inspect or ask:
                if changed:
                    st.warning("Review the updated evidence and submit again. Nothing was saved.")
                elif filing_changed and save:
                    st.warning("The filing review changed. Check your draft again. Nothing was saved.")
                elif review_changed and save:
                    st.warning("The KPI review changed. Recheck your reasoning before submitting again. "
                               "Your draft is still here. Nothing was saved.")
                elif targets_changed and (save or prior_targets[1]):
                    st.warning("Guidance changed. Check the operating test and choose Preview before locking again. "
                               "Your draft is still here. Nothing was saved.")
                elif save and receipt and receipt.challenge != challenge:
                    st.warning("The alternatives or their evidence changed. Choose Preview before locking again.")
                elif save and compare_others != bool(receipt and receipt.analogies):
                    st.warning("Choose Preview before locking to confirm the comparison with other holdings.")
                elif save and (pair[1].saved_at if pair else "") != (
                        receipt.pair_warning[0] if receipt and receipt.pair_warning else ""):
                    st.warning("Choose Preview before locking to confirm the earlier pair comparison.")
                elif save and calibrate and not (receipt and receipt.calibrated):
                    st.warning("Choose Preview before locking to compare this rule with earlier challenges.")
                elif feedback_changed and save:
                    st.warning("Recent estimate results changed. Review the updated evidence and submit again. "
                               "Your draft is still here. Nothing was saved.")
                elif not start or not end or not 70 <= (end - start).days <= 105 or end < first:
                    st.warning("Choose a direct quarter spanning 71–106 days inclusive and ending after today.")
                elif not _USD.fullmatch(amount):
                    st.warning("Use full dollars with up to 16 digits and two decimal places.")
                elif measure_ref and not reason:
                    st.warning("Enter the assumption behind this operating test.")
                elif not reason.isprintable() or not alternative.isprintable():
                    st.warning("Use one line of plain text per explanation.")
                elif measure_ref and save and not (isinstance(receipt, _GuidancePreview) and receipt.test):
                    st.warning("Choose Preview before locking to check the selected operating test.")
                elif not _valid_test(test["review_when"], threshold, test["review_by"], end):
                    st.warning("Choose Below or Above with a threshold in full USD and any review date after quarter end. "
                               "To skip the test, choose Off and clear both fields.")
                elif not _valid_range(low, amount, high):
                    st.warning("Enter a low and a higher amount that include your estimate, or leave both blank.")
                elif not confidence.valid(chance, low):
                    st.warning("Enter both range endpoints and a whole percent from 0 to 100, or clear confidence.")
                elif (effect or before_review) and not use_filing:
                    st.warning("Link this filing review to your forecast or clear the two review fields.")
                elif use_filing and (not effect or not effect.isprintable()):
                    st.warning("Describe how the filing review affected your forecast in one line.")
                elif before_review and not _USD.fullmatch(before_review):
                    st.warning("Enter your estimate before review in full USD with up to two decimal places.")
                elif initial and not change:
                    st.warning("Describe how the earlier lesson changed your reasoning or clear the earlier estimate.")
                elif initial and not _USD.fullmatch(initial):
                    st.warning("Enter the earlier estimate in full dollars with up to two decimal places.")
                elif change and not change.isprintable():
                    st.warning("Describe the change in one line of plain text.")
                elif any(r.sec_cik == key[1] and r.end == end.isoformat()
                         and (r.basis in _INCOME) == (basis in _INCOME) for r in rows):
                    st.warning("An expectation for this measure and quarter end is already locked.")
                elif any(r.sec_cik == key[1] and r.end == end.isoformat() and r.start != start.isoformat()
                         for r in rows):
                    st.warning("A locked estimate has a different start. Select its exact quarter under Fiscal dates.")
                elif inspect or ask:
                    preview = Expectation(*key, str(start), str(end), basis, amount, cutoff.isoformat(),
                                          reason=reason, alternative=alternative,
                                          lesson_ref=lesson if change else "", lesson_change=change, before_lesson_usd=initial,
                                          low_usd=low, high_usd=high, range_confidence=chance, **measure, **test, **filing)
                    if use_filing:
                        st.text("Proposed use of the filing review · " + effect, width="stretch")
                        if before_review:
                            st.caption(ForecastRevision(Decimal(before_review), Decimal(amount)).test(low, high))
                    if change:
                        st.text("Proposed use of the lesson · " + change, width="stretch")
                    if initial:
                        st.text(f"My earlier estimate · USD {Decimal(initial):,f} · Draft · USD {Decimal(amount):,f}",
                                width="stretch")
                        st.caption(ForecastRevision(Decimal(initial), Decimal(amount)).test(low, high))
                else:
                    try:
                        _save(project_root, ids, revision, key, start.isoformat(), end.isoformat(), basis, amount,
                              reason=reason, alternative=alternative, thesis_ref=thesis_ref if link else "",
                              low_usd=low, high_usd=high, lesson_ref=lesson if change else "", lesson_change=change,
                              before_lesson_usd=initial, snapshot=None if key in incomplete else snapshots.get(key),
                              inventory=inventory,
                              guidance_receipt=receipt, history=history, lesson_context=lesson_context,
                              kpi_context=kpi_context, filing_context=filing_review[1] if filing_review else None,
                              judgment=judgment, rule_context=rule_context, range_confidence=chance,
                              repeat_state=st.session_state, **measure, **test, **filing)
                        st.session_state["hp-expectation-saved"] = ids
                        st.session_state.pop(preview_key, None)
                        st.rerun()
                    except _FilingReviewChanged:
                        st.warning("The filing review changed. Check the sources again. "
                                   "Your draft is still here. Nothing was saved.")
                    except _KpiChanged:
                        st.warning("The KPI review changed. Check the filing and rule again. "
                                   "Your draft is still here. Nothing was saved.")
                    except _ReplayChanged:
                        st.warning("The earlier results or draft inputs changed. Choose Preview before locking again. "
                                   "Your draft is still here. Nothing was saved.")
                    except _MarginsChanged:
                        st.warning("Margin evidence changed. Choose Preview before locking again. "
                                   "Your draft is still here. Nothing was saved.")
                    except _GuidanceChanged:
                        st.warning("Guidance changed or the preview no longer matches this draft. "
                                   "Choose Preview before locking again. "
                                   "Your draft is still here. Nothing was saved.")
                    except (ValueError, OSError, RecursionError):
                        st.warning("Could not save. Check the holding, dates, earlier lesson, thesis and estimates.")
        if preview:
            from src.holdings_forecast_challenge import render_challenge
            from src.holdings_guidance import render_draft_guidance
            from src.holdings_measure_guidance import render_preview
            if feedback_changed:
                st.caption("Recent results changed. This preview uses the updated evidence.")
            paired = [r for r in active if (r.ticker, r.sec_cik) == key and r.start == preview.start
                      and r.end == preview.end and _utc_timestamp(r.saved_at) <= cutoff]
            margins, prior, previous = _preview(st, holdings[key], [*paired, preview], snapshots.get(key),
                                                inventory, cutoff, draft=preview)
            thesis_warning = ()
            pair_warning = ()
            if pair:
                from src.holdings_pair_draft import preview as pair_preview
                pair_warning = pair_preview(st, profile, pair, watchlist, preview, cutoff)
            first_range = ()
            if firsts and preview.low_usd:
                from src.holdings_revision_bands import preview as preview_revision
                first_range = preview_revision(st, profile, firsts, preview)
            if thesis and rule_context:
                from src.holdings_thesis_preview import preview as preview_warning
                thesis_warning = preview_warning(st, project_root, profile, preview, rule_context)
            render_challenge(st, challenges, preview, prior, previous, picked, ask, income=basis in _INCOME)
            from src.holdings_prediction_alignment import preview as compare_predictions
            prediction_ranges = (compare_predictions(st, project_root, profile, preview, firsts, cutoff, active)
                                 if confirmed else ())
            prior_measures = ()
            if confirmed and profile and rule_context and inventory:
                from src.holdings_prior_measures import preview as measure_replay
                prior_measures = measure_replay(st, project_root, profile, active, preview, rule_context)
            calibration = ()
            if calibrate:
                from src.holdings_rule_calibration import render_replay
                calibration = render_replay(st, project_root, profile, active, preview, rule_context)
            analogies = ()
            if compare_others:
                from src.holdings_draft_analogies import render as compare_reasoning
                analogies = compare_reasoning(st, profile, active, preview, rule_context)
            replay = _error_replay(holdings[key], active, preview, snapshots.get(key), inventory, cutoff,
                                   quarters=quarters)
            if replay:
                render_error_replay(st, preview, replay)
            revenue, guidance = render_draft_guidance(st, project_root, preview, history=history, firsts=firsts)
            model_history = ()
            if rule_context and inventory and active and basis not in _INCOME:
                from src.holdings_draft_benchmark import preview as preview_model
                model_history = preview_model(st, profile, active, preview, rule_context)
            sales_warning = ()
            if rule_context and inventory and preview.low_usd and basis not in _INCOME:
                from src.holdings_repeat_draft import preview as preview_sales
                sales_warning = preview_sales(st, profile, preview, guidance, rule_context)
            render_review_examples(st, preview, guidance)
            operating = render_preview(st, project_root, preview) if confirmed else None
            earlier = baseline = ""
            if preview.measure_ref:
                from src.holdings_operating_test import render_test_history
                earlier, baseline = render_test_history(st, project_root, preview, history)
            stored = st.session_state.get("personal-sec-filings:local") if earlier else None
            monitor = stored[2][1] if stored and len(stored) == 3 and stored[2] else None
            # An ordinary draft can show a different comparison even when the source itself is unchanged.
            compared = bool(prior or previous or guidance or margins or replay or history or prediction_ranges or model_history
                            or prior_measures or analogies or thesis_warning or first_range or pair_warning or sales_warning)
            st.session_state[preview_key] = scope, _GuidancePreview(
                revenue, operating, _test_signature(preview, compared=compared), earlier, monitor, margins,
                replay, baseline, prior, compared=compared, previous_quarter=previous, challenge=challenge,
                calibration=calibration, calibrated=calibrate, prediction_ranges=prediction_ranges,
                prior_measures=prior_measures, analogies=analogies, thesis_warning=thesis_warning,
                first_range=first_range, pair_warning=pair_warning, sales_warning=sales_warning,
                model_history=model_history)
