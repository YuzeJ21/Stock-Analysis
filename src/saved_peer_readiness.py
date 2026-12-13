"""Read old local peer reports without reviving pre-review valuations."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd
from yaml import YAMLError

from src.paths import PROJECT_ROOT
from src.readiness_engine import _load_thresholds


_VALUATION_FLAGS = (
    "peer_valuation_ready",
    "peer_valuation_comparison_ready",
    "peer_dcf_comparison_ready",
)
_READY = {"true", "1", "1.0", "yes", "y", "ready"}


def _count(value: object) -> int:
    # A column with some blank rows can be loaded as floats by pandas.
    text = str(value).strip().removesuffix(".0")
    try:
        return int(text) if text.isdecimal() else -1
    except ValueError:
        return -1


def peer_valuation_held(*sources: object) -> bool:
    """Explicit holds take precedence over broad peer or trend readiness."""
    for row in sources:
        if not isinstance(row, Mapping):
            continue
        if (
            str(row.get("peer_blocker_type")).strip().lower()
            == "peer_comparability_unreviewed"
        ):
            return True
        if any(
            key in row and str(row[key]).strip().lower() not in _READY
            for key in _VALUATION_FLAGS
        ):
            return True
    return False


def _guard_row(row: dict[str, Any], minimum: int) -> dict[str, Any]:
    """Only withhold claims. Never infer approval from a peer price or a trend."""
    ready = _count(row.get("peer_valuation_ready_count"))
    claimed = any(
        str(row.get(key)).strip().lower() in _READY for key in _VALUATION_FLAGS
    )
    stale_action = (
        "peer trend and valuation comparison are ready"
        in str(row.get("next_peer_action")).lower()
    )
    if not claimed and not stale_action and ready <= 0:
        return row

    eligible = _count(row.get("peer_valuation_anchor_eligible_count"))
    mapped = _count(row.get("peer_count"))
    # Some mapped peers may have blockers while enough others qualify.
    coherent = (
        "peer_valuation_anchor_blockers" in row and 0 < ready <= eligible <= mapped
    )
    partial = coherent and not claimed and ready < minimum
    if (
        coherent and claimed and 0 < minimum <= ready and not peer_valuation_held(row)
    ) or (partial and not stale_action):
        return row

    result = row.copy()
    for key in _VALUATION_FLAGS:
        if key in row:
            result[key] = "False" if isinstance(row[key], str) else False
    if "peer_valuation_ready_count" in row and not partial:
        result["peer_valuation_ready_count"] = 0
    blocker = str(row.get("peer_blocker_type")).strip().lower()
    if blocker in {"", "nan", "none", "<na>", "ready"}:
        result["peer_blocker_type"] = "peer_comparability_unreviewed"
        result["missing_peer_reason"] = (
            "The saved report lacks sufficient verified valuation anchors."
        )
    if (
        stale_action
        or result.get("peer_blocker_type") == "peer_comparability_unreviewed"
    ):
        result["next_peer_action"] = (
            "Review each peer's role, relationship rationale, comparability basis and valuation eligibility."
        )
    return result


def guard_saved_peer_rows(
    rows: list[dict[str, Any]], *, root: Path = PROJECT_ROOT
) -> list[dict[str, Any]]:
    """Apply the current local readiness policy once per saved report."""
    if not rows:
        return rows
    try:
        minimum = _count(_load_thresholds(root)["peer_ready"]["min_peers"])
    except (OSError, ValueError, TypeError, AttributeError, KeyError, YAMLError):
        minimum = -1
    return [_guard_row(row, minimum) for row in rows]


def guard_saved_peer_frame(
    frame: pd.DataFrame, *, root: Path = PROJECT_ROOT
) -> pd.DataFrame:
    """Leave the cached frame and the original file intact."""
    rows = frame.to_dict("records")
    checked = guard_saved_peer_rows(rows, root=root)
    if all(original is current for original, current in zip(rows, checked)):
        return frame
    return pd.DataFrame.from_records(checked, index=frame.index)
