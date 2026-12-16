"""Compare local staged peer evidence by directed pair without importing it."""

import csv
import os
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.paths import resolve_data_profile, resolve_project_root
from src.peer_evidence_quality import has_peer_candidate_state, peer_review_gaps
from src.peer_mapping_source_review import _is_placeholder, peer_command_symbol
from src.providers.local_importer import peer_patch_review
from src.providers.local_schemas import normalize_columns
from src.workspace_authorization import MODE_ENV, protected_workspace_mode


@dataclass(frozen=True)
class StagedPeerRow:
    ticker: str
    peer_ticker: str
    peer_group: str
    source: str
    as_of_date: str
    status: str
    missing_fields: tuple[str, ...]
    saved_source: str = ""
    saved_as_of_date: str = ""
    review_fields: tuple[tuple[str, str, str], ...] = ()
    changed_fields: tuple[str, ...] = ()
    hold_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class StagedPeerReview:
    rows: tuple[StagedPeerRow, ...] = ()
    unchanged: int = 0
    excluded: int = 0
    warning: str = ""
    exclusion_counts: tuple[tuple[str, int], ...] = ()


def _records(path: Path, required: set[str]):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        headers = normalize_columns(reader.fieldnames or [])
        if "" in headers or not required.issubset(headers) or len(set(headers)) != len(headers):
            raise csv.Error("Ambiguous columns")
        reader.fieldnames = headers
        for row in reader:
            if None in row or None in row.values():
                raise csv.Error("Incomplete record")
            yield row


def _companies(path: Path) -> set[str]:
    seen, companies = Counter(), set()
    for row in _records(path, {"ticker"}):
        symbol = peer_command_symbol(row["ticker"])
        seen[symbol] += 1
        if symbol and row.get("asset_type", "company").strip().lower() == "company":
            companies.add(symbol)
    return {symbol for symbol in companies if seen[symbol] == 1}


def _pair(row: dict[str, str]) -> tuple[str, str]:
    return peer_command_symbol(row["ticker"]), peer_command_symbol(row["peer_ticker"])


def _peer_records(path: Path) -> list[dict[str, str]]:
    return list(_records(path, {"ticker", "peer_ticker"})) if path.exists() else []


def load_staged_peer_review(root: Path) -> StagedPeerReview:
    """Show only unique, known local relationships absent from or different to saved evidence."""
    if os.getenv(MODE_ENV) != "local" or protected_workspace_mode():
        return StagedPeerReview()
    try:
        profile = resolve_data_profile(project_root=root)
        if profile.name != "local":
            return StagedPeerReview()
        data = resolve_project_root(root) / "data/local"
        pending = data / "imports/peers.csv"
        saved = data / "peers.csv"
        roster = data / "reports/ticker_readiness_report.csv"
        for path in (pending, saved, roster):
            if path.resolve() != path or (path.exists() and not path.is_file()):
                raise ValueError("Expected a regular local file")
        stage = _peer_records(pending)
        if not stage:
            return StagedPeerReview()
        originals = _peer_records(saved)
        companies = _companies(roster)
    except (OSError, ValueError, csv.Error, RuntimeError):
        return StagedPeerReview(warning="Could not compare staged peers. Check the local peer files and company list.")

    saved_by_pair = {_pair(row): row for row in originals}
    saved_counts = Counter(map(_pair, originals))
    staged_counts = Counter(map(_pair, stage))
    rows = []
    unchanged = 0
    excluded = Counter()
    today = datetime.now(timezone.utc).date()
    for row in stage:
        key = _pair(row)
        ticker, peer = key
        if has_peer_candidate_state(row.get("candidate_state")):
            excluded["Candidate relationships"] += 1
            continue
        if ticker == peer:
            excluded["Self comparisons"] += 1
            continue
        if ticker not in companies or peer not in companies:
            excluded["Unverified company records"] += 1
            continue
        if saved_counts[key] > 1 or staged_counts[key] > 1:
            excluded["Duplicate pairs"] += 1
            continue
        original = saved_by_pair.get(key, {})
        changes, hold = peer_patch_review({**row, "ticker": ticker, "peer_ticker": peer}, original or None, today)
        if original and not changes and not hold:
            unchanged += 1
            continue
        gaps = peer_review_gaps(row, today)
        current_date = row.get("as_of_date", "").strip()
        previous_date = original.get("as_of_date", "").strip()
        reasons = tuple(hold["reasons"]) if hold else ()
        if "older_as_of_date" in reasons:
            gaps += ("older_source_date",)
        if "invalid_saved_as_of_date" in reasons:
            gaps += ("saved_source_date",)
        if _is_placeholder(row.get("peer_group")):
            gaps = ("peer_group", *gaps)
        fields = []
        for key, label in (
            ("sector", "sector"), ("industry", "industry"),
            ("peer_role", "role"), ("relationship_rationale", "rationale"),
            ("comparability_basis", "comparability"), ("valuation_anchor_eligible", "valuation use"),
        ):
            if key in {"sector", "industry"} and key not in changes:
                continue
            staged_value, saved_value = row.get(key, "").strip(), original.get(key, "").strip()
            if staged_value or saved_value:
                fields.append((label, staged_value, saved_value))
        rows.append(StagedPeerRow(
            ticker=ticker, peer_ticker=peer, peer_group=row.get("peer_group", "").strip(),
            source=row.get("source", "").strip(), as_of_date=current_date,
            status="changed" if original else "new", missing_fields=gaps,
            saved_source=original.get("source", "").strip(), saved_as_of_date=previous_date,
            review_fields=tuple(fields), changed_fields=changes,
            hold_reasons=reasons,
        ))
    return StagedPeerReview(tuple(rows), unchanged, sum(excluded.values()), exclusion_counts=tuple(excluded.items()))
