"""Compare local staged peer evidence by directed pair without importing it."""

import csv
import os
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from src.paths import resolve_data_profile, resolve_project_root
from src.peer_evidence_quality import peer_review_gaps
from src.peer_mapping_source_review import _is_placeholder, _pair_digest, _read_csv, peer_command_symbol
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


@dataclass(frozen=True)
class StagedPeerReview:
    rows: tuple[StagedPeerRow, ...] = ()
    unchanged: int = 0
    excluded: int = 0
    warning: str = ""


def _companies(path: Path) -> set[str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        headers = [name.strip().lower() for name in reader.fieldnames or ()]
        if "ticker" not in headers or len(set(headers)) != len(headers):
            raise csv.Error("Ambiguous company list")
        reader.fieldnames = headers
        seen, companies = Counter(), set()
        for row in reader:
            if None in row or None in row.values():
                raise csv.Error("Incomplete company record")
            symbol = peer_command_symbol(row["ticker"])
            seen[symbol] += 1
            if symbol and row.get("asset_type", "company").strip().lower() == "company":
                companies.add(symbol)
        return {symbol for symbol in companies if seen[symbol] == 1}


def _pair(row: dict[str, str]) -> tuple[str, str]:
    return peer_command_symbol(row["ticker"]), peer_command_symbol(row["peer_ticker"])


def _digest(row: dict[str, str]) -> str:
    ticker, peer = _pair(row)
    return _pair_digest("local", {**row, "ticker": ticker, "peer_ticker": peer})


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
        stage = _read_csv(pending, require_pair_keys=True)
        if not stage:
            return StagedPeerReview()
        originals = _read_csv(saved, require_pair_keys=True)
        companies = _companies(roster)
    except (OSError, ValueError, csv.Error, RuntimeError):
        return StagedPeerReview(warning="Could not compare staged peers. Check the local peer files and company list.")

    saved_by_pair = {_pair(row): row for row in originals}
    saved_counts = Counter(map(_pair, originals))
    staged_counts = Counter(map(_pair, stage))
    rows = []
    unchanged = excluded = 0
    today = datetime.now(timezone.utc).date()
    for row in stage:
        key = _pair(row)
        ticker, peer = key
        if (
            ticker == peer or ticker not in companies or peer not in companies
            or saved_counts[key] > 1 or staged_counts[key] > 1
            or not _is_placeholder(row.get("candidate_state"))
        ):
            excluded += 1
            continue
        original = saved_by_pair.get(key, {})
        if original and _digest(original) == _digest(row):
            unchanged += 1
            continue
        gaps = peer_review_gaps(row, today)
        current_date = row.get("as_of_date", "").strip()
        previous_date = original.get("as_of_date", "").strip()
        if previous_date and "as_of_date" not in gaps:
            try:
                if date.fromisoformat(current_date) < date.fromisoformat(previous_date):
                    gaps += ("older_source_date",)
            except ValueError:
                gaps += ("saved_source_date",)
        if _is_placeholder(row.get("peer_group")):
            gaps = ("peer_group", *gaps)
        fields = []
        for key, label in (
            ("peer_role", "role"), ("relationship_rationale", "rationale"),
            ("comparability_basis", "comparability"), ("valuation_anchor_eligible", "valuation use"),
        ):
            staged_value, saved_value = row.get(key, "").strip(), original.get(key, "").strip()
            if staged_value or saved_value:
                fields.append((label, staged_value, saved_value))
        rows.append(StagedPeerRow(
            ticker=ticker, peer_ticker=peer, peer_group=row.get("peer_group", "").strip(),
            source=row.get("source", "").strip(), as_of_date=current_date,
            status="changed" if original else "new", missing_fields=gaps,
            saved_source=original.get("source", "").strip(), saved_as_of_date=previous_date,
            review_fields=tuple(fields),
        ))
    return StagedPeerReview(tuple(rows), unchanged, excluded)
