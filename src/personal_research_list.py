"""Private tracked issuers and read-only filing checks over saved observations."""

from contextlib import contextmanager
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from src.company_research_notes import CompanyNotesScope, load_company_notes, valid_notes_cik
from src.company_sec_online_preview import _utc_timestamp
from src.online_company_search import (
    ONLINE_COMPANY_SESSION_KEY, _trusted_result, online_company_candidate_for_route,
)
from src.online_filing_context import same_filing_metadata, validated_filing_inventory
from src.online_research_context_store import (
    MAX_SNAPSHOTS_PER_SCOPE,
    find_saved_filing_pair, list_research_context_scopes, list_research_contexts, load_research_context,
)
from src.providers.sec_submissions import sec_filing_index_url
from src.research_thesis_journal import JournalState, derive_journal_state
from src.sec_association_receipt import _json_object
from src.sec_research_review import FIELDS, _hex, _ticker, compare_reviews, list_reviews
from src.sec_review_disposition import (
    SUPPORTED_DISPOSITION_COMPANIES, list_open_dispositions, resolve_pair, valid_disposition_scope,
)
from src.workspace_authorization import protected_workspace_mode


MAX_TRACKED_ISSUERS = 10
_COMPARISON_SNAPSHOT_LIMIT = 10
_MAX_LIST_BYTES = 16 * 1024
_SCHEMA = "personal-research-list-v1"
_ORIGINS = {"sec_directory", "saved_research", "reviewed_identity"}


@dataclass(frozen=True)
class TrackedIssuer:
    ticker: str
    sec_cik: str
    title: str
    origin: str

    def __post_init__(self):
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not isinstance(self.title, str) or not 0 < len(self.title) <= 160
                or not self.title.isprintable() or self.title.strip() != self.title
                or self.origin not in _ORIGINS):
            raise ValueError("Invalid tracked issuer")


@dataclass(frozen=True)
class TrackedResearch:
    status: str
    workbench_query: dict[str, str] | None = None
    observed_at: str = ""
    period_end: str = ""
    unavailable_evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class FilingSource:
    accession: str
    form: str
    period_end: str
    filed: str
    observed_at: str
    source_url: str
    period_start: str = ""
    filing_url: str = ""


@dataclass(frozen=True)
class FilingFigure:
    field: str
    previous: str | None
    current: str | None
    status: str
    reason: str | None = None


@dataclass(frozen=True)
class FilingComparison:
    basis: str
    figures: tuple[FilingFigure, ...]

    @property
    def has_figures(self):
        return any(figure.previous is not None for figure in self.figures)


@dataclass(frozen=True)
class OpenFilingQuestion:
    text: str
    recorded_at: str
    prior: FilingSource
    current: FilingSource
    workbench_query: dict[str, str]


@dataclass(frozen=True)
class FilingFollowUps:
    open_questions: tuple[OpenFilingQuestion, ...] = ()
    question_scope_status: str = "unsupported"
    note_status: str = "empty"
    journal_due: str = ""
    journal_overdue: bool = False
    journal: JournalState | None = field(default=None, repr=False)
    catalysts: tuple = field(default=(), repr=False)
    outcomes: tuple = field(default=(), repr=False)


@dataclass(frozen=True)
class SavedFilingInventory:
    inventory: dict | None = None
    unavailable: bool = False


@dataclass(frozen=True)
class SavedValuation:
    label: str
    saved_on: str
    query: dict[str, str]


@dataclass(frozen=True)
class FilingInboxRow:
    issuer: TrackedIssuer
    status: str
    current: FilingSource | None = None
    baseline: FilingSource | None = None
    workbench_query: dict[str, str] | None = None
    comparison: FilingComparison | None = None
    saved_inventory: SavedFilingInventory = field(default_factory=SavedFilingInventory, compare=False, repr=False)
    valuation: SavedValuation | None = None


@dataclass(frozen=True)
class CurrentReport:
    form: str
    filed: str
    observed_at: str
    source_url: str
    results_item: bool


@dataclass(frozen=True)
class FilingUpdates:
    periodic: tuple[FilingSource, ...] = ()
    current_reports: tuple[CurrentReport, ...] = ()


@dataclass(frozen=True)
class FilingReviewItem:
    issuer: TrackedIssuer
    new_filing: FilingSource | None
    changed_fields: tuple[str, ...]
    held_fields: tuple[str, ...]
    held_status: str | None
    workbench_query: dict[str, str] | None
    open_question_count: int
    latest_question: OpenFilingQuestion | None
    updates: FilingUpdates
    journal_due: str = ""
    journal_overdue: bool = False
    journal_query: dict[str, str] | None = None
    journal_reason: str = ""


def personal_research_list_enabled(profile_key):
    return profile_key in ("default", "local") and not protected_workspace_mode()


def _require_local(profile_key):
    if not personal_research_list_enabled(profile_key):
        raise ValueError("Personal research lists require a local research profile")


@contextmanager
def _list_directory(root, *, create=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(Path(root).resolve(), flags)
    try:
        for component in ("outputs", "local", "personal-research-lists"):
            if create:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
                else:
                    os.fsync(descriptor)
            try:
                child = os.open(component, flags, dir_fd=descriptor)
            except FileNotFoundError:
                if create:
                    raise
                yield None
                return
            os.close(descriptor)
            descriptor = child
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("Invalid personal research list directory")
        yield descriptor
    finally:
        os.close(descriptor)


def _read_list(directory, profile_key):
    if directory is None:
        return ()
    try:
        descriptor = os.open(f"{profile_key}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return ()
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= _MAX_LIST_BYTES):
            raise ValueError("Invalid personal research list file")
        raw = stream.read(_MAX_LIST_BYTES + 1)
    if len(raw) > _MAX_LIST_BYTES:
        raise ValueError("Personal research list file is too large")
    data = _json_object(raw, "Invalid personal research list")
    checksum = data.pop("sha256", None)
    if (set(data) != {"schema", "profile_key", "issuers"} or data["schema"] != _SCHEMA
            or data["profile_key"] != profile_key or not isinstance(data["issuers"], list)
            or len(data["issuers"]) > MAX_TRACKED_ISSUERS or checksum != sha256(_json(data)).hexdigest()):
        raise ValueError("Invalid personal research list scope")
    try:
        rows = tuple(TrackedIssuer(**row) for row in data["issuers"])
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid personal research list entries") from exc
    if len({row.sec_cik for row in rows}) != len(rows):
        raise ValueError("Repeated issuer in personal research list")
    return rows


def load_research_list(profile_key, *, project_root):
    _require_local(profile_key)
    with _list_directory(project_root) as directory:
        return _read_list(directory, profile_key)


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _publish_list(directory, profile_key, rows):
    data = dict(schema=_SCHEMA, profile_key=profile_key, issuers=[asdict(row) for row in rows])
    raw = _json(dict(data, sha256=sha256(_json(data)).hexdigest())) + b"\n"
    if len(raw) > _MAX_LIST_BYTES:
        raise ValueError("Personal research list file is too large")
    _publish_private_file(directory, f"{profile_key}.json", raw)


def _monitor_cache_name(profile_key):
    return f"{profile_key}.monitor.json.gz"


def _publish_private_file(directory, destination, raw):
    """Atomically publish a list or its derived Monitor cache under the same lock."""
    pending = f".research-list-{uuid4().hex}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(pending, flags, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            if stream.write(raw) != len(raw):
                raise OSError("Incomplete personal research list write")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, destination, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(pending, dir_fd=directory)
        except FileNotFoundError:
            pass


def _publish_membership(directory, profile_key, current, updated):
    """Publish a changed list under its exclusive lock and invalidate prior checks."""
    from src.personal_refresh_store import membership_restrictions

    retained = membership_restrictions(directory, profile_key, current, updated)
    name = _monitor_cache_name(profile_key)
    if retained:
        previous = os.stat(name, dir_fd=directory, follow_symlinks=False)
        _publish_list(directory, profile_key, updated)
        try:
            _publish_private_file(directory, name, retained)
        except OSError:
            # A failed rename leaves the old cache in place. Restore its list
            # under the same lock. A post-rename fsync failure already has a matching pair.
            if os.path.samestat(previous, os.stat(name, dir_fd=directory, follow_symlinks=False)):
                _publish_list(directory, profile_key, current)
            raise
        return
    _publish_list(directory, profile_key, updated)
    # Even an identical re-add is a new scope. Never restore an old issuer's check.
    try:
        os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        pass
    else:
        os.fsync(directory)


def _change_list(profile_key, sec_cik, issuer=None, *, project_root):
    _require_local(profile_key)
    with _list_directory(project_root, create=issuer is not None) as directory:
        if directory is None:
            return ()
        fcntl.flock(directory, fcntl.LOCK_EX)
        current = _read_list(directory, profile_key)
        matching = next((row for row in current if row.sec_cik == sec_cik), None)
        if issuer is not None:
            if matching is not None:
                if matching.ticker != issuer.ticker:
                    raise ValueError("Issuer already tracked under a different ticker")
                return current
            if len(current) == MAX_TRACKED_ISSUERS:
                raise ValueError("The personal research list is full")
            updated = (*current, issuer)
        else:
            if matching is None:
                return current
            updated = tuple(row for row in current if row.sec_cik != sec_cik)
        _publish_membership(directory, profile_key, current, updated)
        return updated


def _search_issuers(session_state):
    result = session_state.get(ONLINE_COMPANY_SESSION_KEY)
    if not isinstance(result, dict) or not isinstance(result.get("candidates"), list):
        return ()
    rows = []
    for row in result["candidates"][:20]:
        ticker = row.get("ticker") if isinstance(row, dict) else None
        if not _ticker(ticker):
            continue
        candidate = online_company_candidate_for_route(ticker, session_state)
        if candidate is not None and valid_notes_cik(candidate["cik"]):
            title = candidate["title"].strip()[:160].strip()
            if not title.isprintable():
                title = ticker
            rows.append(TrackedIssuer(ticker, candidate["cik"], title, "sec_directory"))
    return tuple(rows)


def saved_research_issuer(snapshot):
    """Qualify the issuer from one loaded snapshot's saved filing identity."""
    ticker, cik = snapshot["ticker"], snapshot["sec_cik"]
    issuer = TrackedIssuer(ticker, cik, ticker, "saved_research")
    return issuer if _inventory(snapshot, issuer) is not None else None


def research_issuer_choices(profile_key, session_state, *, project_root):
    """Offer verified search associations, saved scopes, and bounded historical mappings."""
    _require_local(profile_key)
    options = {(row.ticker, row.sec_cik): row for row in _search_issuers(session_state)}
    index = list_research_context_scopes(profile_key, project_root=project_root, limit=MAX_TRACKED_ISSUERS)
    scopes_held = bool(index["errors"])
    for scope in index["scopes"]:
        ticker, cik = scope["ticker"], scope["sec_cik"]
        if (ticker, cik) in options:
            continue
        try:
            snapshot = load_research_context(scope["latest_snapshot_id"], profile_key=profile_key,
                ticker=ticker, sec_cik=cik, project_root=project_root)
            issuer = saved_research_issuer(snapshot)
            if issuer is None:
                raise ValueError("Saved issuer filing identity unavailable")
        except (OSError, ValueError):
            scopes_held = True
        else:
            options[(ticker, cik)] = issuer
    for ticker, cik in SUPPORTED_DISPOSITION_COMPANIES.items():
        options.setdefault((ticker, cik), TrackedIssuer(ticker, cik, ticker, "reviewed_identity"))
    return tuple(options[key] for key in sorted(options)), scopes_held


def add_research_issuer(profile_key, ticker, sec_cik, session_state, *, project_root, saved_snapshot_id=None):
    if saved_snapshot_id is None:
        choices, _ = research_issuer_choices(profile_key, session_state, project_root=project_root)
        issuer = next((row for row in choices if (row.ticker, row.sec_cik) == (ticker, sec_cik)), None)
    else:
        _require_local(profile_key)
        snapshot = load_research_context(saved_snapshot_id, profile_key=profile_key,
            ticker=ticker, sec_cik=sec_cik, project_root=project_root)
        issuer = saved_research_issuer(snapshot)
    if issuer is None:
        raise ValueError("Issuer does not match verified research evidence")
    return _change_list(profile_key, issuer.sec_cik, issuer, project_root=project_root)


def remove_research_issuer(profile_key, sec_cik, *, project_root):
    if not valid_notes_cik(sec_cik):
        raise ValueError("Invalid tracked issuer")
    return _change_list(profile_key, sec_cik, project_root=project_root)


def _workbench_query(issuer, snapshot=None, baseline=None, *, review_ids=None, section="notes"):
    query = dict(mode="research", page="company-workbench", ticker=issuer.ticker, section=section)
    if snapshot is None:
        query["notes_cik"] = issuer.sec_cik
        if review_ids is not None:
            query["sec_pair"] = ".".join(review_ids)
    else:
        query.update(research_cik=issuer.sec_cik, research_snapshot=snapshot["snapshot_id"])
        if baseline is not None:
            query["research_baseline"] = baseline["snapshot_id"]
    return query


def question_stamp(issuer, question, *, cutoff):
    """Check the date and exact local route of a question from the verified disposition store."""
    query = question.workbench_query
    stamp = _utc_timestamp(question.recorded_at)
    token = query.get("sec_pair") if isinstance(query, dict) else None
    if not stamp or stamp > cutoff or not isinstance(token, str):
        return None
    before, _, after = token.partition(".")
    if not _hex(before) or not _hex(after) or before == after:
        return None
    return stamp if query == _workbench_query(issuer, review_ids=(before, after)) else None


def _inventory(snapshot, issuer, *, as_of=None):
    context = snapshot["context"]
    return validated_filing_inventory(context.get("filing_inventory"), ticker=issuer.ticker,
        expected_cik=issuer.sec_cik, as_of=as_of or _utc_timestamp(snapshot["observed_at"]), allow_historical=True)


def _latest_verified_inventory(snapshots, issuer, *, as_of=None):
    """Rank by filing observation and keep newest-save order for equal instants."""
    candidates = []
    for index, snapshot in enumerate(snapshots):
        raw = snapshot["context"].get("filing_inventory")
        observed = _utc_timestamp(raw.get("observed_at")) if isinstance(raw, Mapping) else None
        captured = _utc_timestamp(snapshot["observed_at"])
        if observed and captured and observed <= captured:
            candidates.append((observed, index))
    # Unverified timestamps only decide scan order. Stop at the first valid receipt.
    for _, index in sorted(candidates, key=lambda item: item[0], reverse=True):
        inventory = _inventory(snapshots[index], issuer, as_of=as_of)
        if inventory is not None:
            return index, inventory
    return None, None


def latest_saved_filing_inventory(snapshots, issuer, *, as_of=None):
    """Select the most recently observed verified inventory from newest-save-first snapshots."""
    return _latest_verified_inventory(snapshots, issuer, as_of=as_of)[1]


def _inventory_source(inventory):
    anchors = [anchor for anchor in inventory["latest"].values() if anchor is not None]
    if not anchors:
        return None
    return max(anchors, key=lambda anchor: _utc_timestamp(anchor["accepted_at"]))


def _tracked_search_status(issuer, session_state):
    candidate = online_company_candidate_for_route(issuer.ticker, session_state)
    if candidate is not None:
        return "search_match" if candidate["cik"] == issuer.sec_cik else "search_mismatch"
    result = _trusted_result(session_state.get(ONLINE_COMPANY_SESSION_KEY))
    if result is not None and any(isinstance(row, Mapping) and row.get("ticker") == issuer.ticker
                                  for row in result["candidates"]):
        return "search_ambiguous"
    return "search_needed"


def tracked_research_access(profile_key, issuer, session_state, *, project_root):
    """Choose an exact saved route or a non-fetching search handoff for this tracked issuer."""
    _require_local(profile_key)
    unavailable = []
    try:
        snapshots = list_research_contexts(profile_key=profile_key, ticker=issuer.ticker,
                                           sec_cik=issuer.sec_cik, project_root=project_root, limit=1)
    except (OSError, ValueError, TypeError):
        unavailable.append("Workbench snapshots")
    else:
        if snapshots:
            latest = snapshots[0]
            inventory = _inventory(latest, issuer)
            filing = _inventory_source(inventory) if inventory is not None else None
            return TrackedResearch("snapshot", _workbench_query(issuer, latest, section="overview"),
                                   latest["observed_at"], filing["period_end"] if filing else "")

    try:
        receipts = list_reviews(project_root, profile_key, issuer.ticker)
    except (OSError, ValueError):
        unavailable.append("annual filing reviews")
    else:
        latest = next((receipt for receipt in reversed(receipts) if receipt["sec_cik"] == issuer.sec_cik), None)
        if latest is not None:
            held = compare_reviews(None, latest)["status"] == "withheld"
            return TrackedResearch("review_held" if held else "review", _workbench_query(issuer),
                                   latest["source_observed_at"], latest["period_end"], tuple(unavailable))

    try:
        scope = CompanyNotesScope(profile_key, issuer.ticker, issuer.sec_cik)
        notes = load_company_notes(scope, project_root=project_root)
    except (OSError, ValueError):
        unavailable.append("issuer notes")
    else:
        if notes.record_count:
            return TrackedResearch("notes", _workbench_query(issuer), unavailable_evidence=tuple(unavailable))

    return TrackedResearch(_tracked_search_status(issuer, session_state), unavailable_evidence=tuple(unavailable))


def _filing_source(anchor, observed_at):
    return FilingSource(anchor["accession"], anchor["form"], anchor["period_end"], anchor["filed"],
                        observed_at, anchor["source_url"])


def _filing_amount(field, *, native=False):
    if native:
        scale = {0: "units", 3: "thousand", 6: "million", 9: "billion"}[field["scale"]]
        return f"{field['reported_text']} {field['unit']} {scale}"
    return f"{field['unit']} {Decimal(str(field['value'])):,f}"


def _snapshot_comparison(pair):
    native = pair.get("comparison_basis") != "quarter_over_quarter"
    figures = []
    for name, metric in pair["fields"].items():
        if metric["status"] == "withheld":
            figures.append(FilingFigure(name, None, None, "withheld", metric["reason"]))
        else:
            figures.append(FilingFigure(name, _filing_amount(metric["baseline"], native=native),
                _filing_amount(metric["current"], native=native), metric["status"]))
    return FilingComparison("same_quarter" if native else "quarter_over_quarter", tuple(figures))


def _saved_snapshot_row(issuer, snapshots, inventory):
    latest, *older = snapshots
    exact_pair = find_saved_filing_pair(older, latest)
    current = _inventory_source(inventory) if inventory is not None else None
    if exact_pair is not None:
        baseline, pair = exact_pair
        def exact_source(filing, filing_inventory):
            period_start = filing.get("period_start", pair.get("period_start", ""))
            period_end = filing.get("period_end", pair.get("period_end", ""))
            anchors = () if filing_inventory is None else (
                *filing_inventory["periods"]["quarterly"], *filing_inventory["earnings_reports"])
            form = next((row["form"] for row in anchors if row["accession"] == filing["accession"]), "SEC filing")
            return FilingSource(filing["accession"], form, period_end, filing["filed"],
                                filing["observed_at"], filing["source_url"], period_start)
        return FilingInboxRow(issuer, "exact_pair", exact_source(pair["current"], inventory),
            exact_source(pair["baseline"], _inventory(baseline, issuer)),
            _workbench_query(issuer, latest, baseline), _snapshot_comparison(pair))
    if current is None:
        return None
    for prior in older:
        prior_inventory = _inventory(prior, issuer)
        baseline = _inventory_source(prior_inventory) if prior_inventory is not None else None
        if baseline is None:
            continue
        if (current["accession"] != baseline["accession"]
                and _utc_timestamp(current["accepted_at"]) > _utc_timestamp(baseline["accepted_at"])
                and _utc_timestamp(inventory["observed_at"]) > _utc_timestamp(prior_inventory["observed_at"])):
            status = "later_saved_filing"
        elif same_filing_metadata(current, baseline):
            status = "same_filing"
        else:
            status = "ordering_unverified"
        return FilingInboxRow(issuer, status, _filing_source(current, inventory["observed_at"]),
            _filing_source(baseline, prior_inventory["observed_at"]), _workbench_query(issuer, latest))
    return FilingInboxRow(issuer, "one_saved_filing", _filing_source(current, inventory["observed_at"]),
                         workbench_query=_workbench_query(issuer, latest))


def _annual_source(packet):
    period_start = packet["fields"][0]["period_start"] if packet["fields"] else ""
    return FilingSource(packet["accession"], packet["form"], packet["period_end"], packet["filing_date"],
                        packet["source_observed_at"], packet["source_url"], period_start,
                        sec_filing_index_url(packet["sec_cik"], packet["accession"]))


def _annual_comparison(before, after, review):
    previous, current = ({field["field"]: field for field in packet["fields"]} for packet in (before, after))
    reasons = {gap["field"]: gap["reason"] for gap in review["gaps"]}
    if review["status"] == "withheld":
        reasons.setdefault("all", "The annual comparison has a held reporting basis.")
    changes = {change["field"] for change in review["changes"] if "value" in change["changed_dimensions"]}
    figures = []
    for name in FIELDS:
        gap = reasons.get(name) or reasons.get("all")
        if gap:
            figures.append(FilingFigure(name, None, None, "withheld", gap))
        else:
            figures.append(FilingFigure(name, _filing_amount(previous[name]), _filing_amount(current[name]),
                                        "changed" if name in changes else "unchanged"))
    return FilingComparison("same_period_annual", tuple(figures))


def _saved_annual_row(profile_key, issuer, project_root):
    saved = [packet for packet in list_reviews(project_root, profile_key, issuer.ticker)
             if packet["sec_cik"] == issuer.sec_cik]
    if not saved:
        return None
    later = saved[-1]
    earlier = saved[-2] if len(saved) > 1 else None
    review = compare_reviews(earlier, later)
    query = _workbench_query(issuer)
    if any(gap["reason"] == "rights_policy_changed" for gap in review["gaps"]):
        return FilingInboxRow(issuer, "withheld", workbench_query=query)
    status = "one_saved_filing"
    comparison = None
    if earlier is not None:
        if later["accession"] == earlier["accession"]:
            status = "same_filing"
        elif (later["filing_date"] > earlier["filing_date"]
                and _utc_timestamp(later["source_observed_at"]) > _utc_timestamp(earlier["source_observed_at"])):
            status = "later_saved_filing"
        else:
            status = "ordering_unverified"
        if valid_disposition_scope(issuer.ticker, issuer.sec_cik):
            ids = (earlier["receipt_id"], later["receipt_id"])
            resolve_pair(saved, *ids, ticker=issuer.ticker)
            query = _workbench_query(issuer, review_ids=ids)
            if status != "ordering_unverified":
                comparison = _annual_comparison(earlier, later, review)
    return FilingInboxRow(issuer, status, _annual_source(later), _annual_source(earlier) if earlier else None,
                          query, comparison)


def _historical_pair_link(issuer, snapshots):
    """Keep the exact replay available without presenting past figures as a new change."""
    after, *older = snapshots
    pair = find_saved_filing_pair(older, after)
    if pair is None:
        return None
    before, _ = pair
    if _inventory(before, issuer) is None:
        return None
    return FilingInboxRow(issuer, "historical_pair", workbench_query=_workbench_query(issuer, after, before))


def _saved_valuation(issuer, latest):
    """Offer the exact historical route without evaluating a multiple on the watchlist."""
    from src.online_research_tools import saved_scenario_inputs

    context = latest["context"]
    peer = context.get("peer_read_through")
    if saved_scenario_inputs(context):
        label = "Saved scenario"
    elif isinstance(peer, dict) and peer.get("status") in {"research_comparison", "withheld"}:
        label = "Peer comparison held" if peer["status"] == "withheld" else "Saved peer review"
    else:
        return None
    return SavedValuation(label, latest["saved_at"][:10], _workbench_query(issuer, latest, section="valuation"))


def _inbox_row(profile_key, issuer, project_root):
    historical = None
    valuation = None
    try:
        snapshots = list_research_contexts(profile_key=profile_key, ticker=issuer.ticker,
            sec_cik=issuer.sec_cik, project_root=project_root, limit=MAX_SNAPSHOTS_PER_SCOPE)
        index, inventory = _latest_verified_inventory(snapshots, issuer)
        baseline = SavedFilingInventory(inventory)
        # All retained observations can restrict use. Only recent saves can supply a comparison.
        recent = snapshots[:_COMPARISON_SNAPSHOT_LIMIT]
        snapshot = _saved_snapshot_row(issuer, recent, inventory) if index == 0 else None
        if index is not None and index > 0:
            if _inventory(recent[0], issuer) is not None:
                snapshot = FilingInboxRow(issuer, "ordering_unverified", workbench_query=_workbench_query(issuer, recent[0]))
            elif index < len(recent):
                historical = _historical_pair_link(issuer, recent[index:])
            if snapshot is None and historical is None:
                historical = FilingInboxRow(issuer, "withheld")
        if snapshots:
            valuation = _saved_valuation(issuer, snapshots[0])
    except (OSError, ValueError, TypeError):
        snapshot = FilingInboxRow(issuer, "unavailable")
        baseline = SavedFilingInventory(unavailable=True)
    if snapshot is not None and snapshot.comparison is not None and snapshot.comparison.has_figures:
        return replace(snapshot, saved_inventory=baseline, valuation=valuation)
    try:
        annual = _saved_annual_row(profile_key, issuer, project_root)
    except (OSError, ValueError, TypeError):
        annual = FilingInboxRow(issuer, "unavailable")
    if annual is not None and annual.comparison is not None and annual.comparison.has_figures:
        return replace(annual, saved_inventory=baseline, valuation=valuation)
    row = snapshot or annual or historical or FilingInboxRow(issuer, "no_saved_filing")
    return replace(row, saved_inventory=baseline, valuation=valuation)


def load_filing_follow_ups(profile_key, issuer, *, project_root):
    """Read current question and journal state without refreshing filing sources."""
    _require_local(profile_key)
    questions = ()
    question_status = "unsupported"
    if valid_disposition_scope(issuer.ticker, issuer.sec_cik):
        try:
            matches, has_gaps = list_open_dispositions(project_root, profile_key, ticker=issuer.ticker,
                                                       sec_cik=issuer.sec_cik)
        except (OSError, ValueError):
            question_status = "unavailable"
        else:
            question_status = "incomplete" if has_gaps else "available"
            questions = tuple(OpenFilingQuestion(record["reason"], record["reviewed_at"],
                _annual_source(before), _annual_source(after),
                _workbench_query(issuer, review_ids=(record["before_id"], record["after_id"])))
                for record, before, after in matches)

    try:
        scope = CompanyNotesScope(profile_key, issuer.ticker, issuer.sec_cik)
        notes = load_company_notes(scope, project_root=project_root)
        journal = derive_journal_state(notes.journal, profile_key=profile_key, ticker=issuer.ticker,
                                       as_of=datetime.now(timezone.utc).isoformat())
    except (OSError, ValueError):
        return FilingFollowUps(questions, question_status, "unavailable")
    return FilingFollowUps(questions, question_status, "available" if notes.record_count else "empty",
                           journal.review_due_date, journal.overdue, journal, notes.catalysts, notes.outcomes)


def check_saved_filing_inbox(profile_key, *, project_root):
    """Read at most ten tracked issuers. All observations remain in their existing stores."""
    tracked = load_research_list(profile_key, project_root=project_root)
    return tuple(_inbox_row(profile_key, row, project_root) for row in tracked)


def filing_review_item(issuer, evidence, follow_ups, *, updates=FilingUpdates()):
    """Summarize one tracked issuer's saved evidence, open questions and checked filing changes."""
    if evidence is not None and evidence.issuer != issuer:
        evidence = None
    figures = evidence.comparison.figures if evidence and evidence.comparison is not None else ()
    changed = tuple(figure.field for figure in figures
                    if figure.status in {"changed", "increased", "decreased", "differs_at_baseline_precision"})
    held = tuple(figure.field for figure in figures if figure.status == "withheld")
    new_filing = evidence.current if evidence and evidence.status in {"exact_pair", "later_saved_filing"} else None
    hold_status = evidence.status if evidence and evidence.status in {
        "ordering_unverified", "unavailable", "withheld", "historical_pair",
    } else None
    has_evidence = bool(new_filing or changed or held or hold_status)
    questions = follow_ups.open_questions
    journal = follow_ups.journal
    due = follow_ups.journal_due
    due_now = bool(due and (follow_ups.journal_overdue or (journal and due == journal.as_of[:10])))
    journal_reason = journal.review_prompt if journal else ""
    if not any((has_evidence, questions, updates.periodic, updates.current_reports, due_now, journal_reason)):
        return None
    if new_filing and any(filing.accession == new_filing.accession for filing in updates.periodic):
        new_filing = None
    return FilingReviewItem(issuer, new_filing, changed, held, hold_status,
                            evidence.workbench_query if has_evidence else None,
                            len(questions), questions[0] if questions else None, updates,
                            journal_due=due if due_now else "", journal_overdue=follow_ups.journal_overdue,
                            journal_query=_workbench_query(issuer) if due_now or journal_reason else None,
                            journal_reason=journal_reason)
