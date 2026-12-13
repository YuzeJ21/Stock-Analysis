from __future__ import annotations

import pandas as pd
from src.peer_mapping_source_review import peer_command_symbol, peer_make_prefix
from src.profile_context import active_readiness_inspection_route


def _format_missing(value: object, fallback: str = "Not available") -> str:
    if value is None:
        return fallback
    try:
        if pd.isna(value):
            return fallback
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null", "<na>"}:
        return fallback
    return text


def _bool_series(frame: pd.DataFrame | None, column: str) -> pd.Series:
    if frame is None or frame.empty or column not in frame.columns:
        return pd.Series(dtype=bool)
    values = frame[column]
    if pd.api.types.is_bool_dtype(values):
        return values.fillna(False).astype(bool)
    return values.fillna("").astype(str).str.strip().str.lower().isin({"true", "1", "yes", "y"})


def _compact_reason(value: object, max_sentences: int = 2, max_chars: int = 260) -> str:
    text = _format_missing(value)
    if text == "Not available":
        return text
    sentences = [part.strip() for part in text.replace("\n", " ").split(". ") if part.strip()]
    compact = ". ".join(sentences[:max_sentences])
    if compact and not compact.endswith((".", "?", "!")):
        compact += "."
    if len(compact) > max_chars:
        compact = compact[: max_chars - 1].rstrip() + "..."
    return compact


def _labels(frame: pd.DataFrame, column: str) -> pd.Series:
    return frame.get(column, pd.Series("", index=frame.index)).fillna("").astype(str).str.strip().str.lower()


def _excluded_mask(frame: pd.DataFrame) -> pd.Series:
    blocker = _labels(frame, "peer_blocker_type")
    return (
        blocker.eq("excluded_asset_type")
        | _labels(frame, "mapping_status").eq("excluded")
        | _labels(frame, "asset_type").isin({"etf", "index_proxy", "fund"})
    )


def peer_trend_ready_mask(frame: pd.DataFrame) -> pd.Series:
    ready = _bool_series(frame, "peer_trend_comparison_ready").reindex(frame.index, fill_value=False)
    return ready & ~_excluded_mask(frame)


def peer_valuation_blocked_mask(frame: pd.DataFrame) -> pd.Series:
    """Separate held company valuations from usable trends and excluded securities."""
    held = _labels(frame, "peer_blocker_type").isin({"peer_comparability_unreviewed", "peer_valuation_blocked"})
    ready = _bool_series(frame, "peer_valuation_comparison_ready").reindex(frame.index, fill_value=False)
    return ~_excluded_mask(frame) & (~ready | held)


def peer_command_symbols(frame: pd.DataFrame) -> pd.Series:
    return _labels(frame, "ticker").map(peer_command_symbol)


def _review_command() -> str:
    return f"{peer_make_prefix()} peer-mapping-source-review DRY_RUN=1 TICKERS="


def peer_source_review_commands(frame: pd.DataFrame) -> pd.Series:
    """Build one dry-run action per valid symbol without interpolating arbitrary input."""
    symbols = peer_command_symbols(frame)
    return (_review_command() + symbols).where(symbols.ne(""), "")


def peer_review_tickers(frame: pd.DataFrame | None) -> list[str]:
    if frame is None or frame.empty:
        return []
    held = frame.loc[~_excluded_mask(frame) & _labels(frame, "peer_blocker_type").eq("peer_comparability_unreviewed")]
    symbols = peer_command_symbols(held)
    return symbols.loc[symbols.ne("")].drop_duplicates().tolist()


def peer_source_review_command(frame: pd.DataFrame) -> str | None:
    selected = peer_review_tickers(frame)[:10]
    if not selected:
        return None
    return _review_command() + ",".join(selected)


def peer_readiness_product_cards(
    peer_readiness_frame: pd.DataFrame | None,
    peer_mapping_queue_frame: pd.DataFrame | None = None,
    peer_unlock_worklist_frame: pd.DataFrame | None = None,
) -> list[dict[str, object]]:
    inspection_command, inspection_note = active_readiness_inspection_route()
    if peer_readiness_frame is None or peer_readiness_frame.empty:
        return [
            {
                "kicker": "PEER READINESS",
                "title": "Peer readiness not ready yet",
                "body": f"Inspect peer readiness before reviewing peer trend, peer valuation, or source-backed peer blockers. {inspection_note}",
                "badges": ["blocked"],
                "command": inspection_command,
            }
        ]

    frame = peer_readiness_frame
    blocked = peer_valuation_blocked_mask(frame)
    applicable = ~_excluded_mask(frame)
    trend_ready = peer_trend_ready_mask(frame)
    valuation_ready = applicable & ~blocked
    dcf_ready = _bool_series(frame, "peer_dcf_comparison_ready") & valuation_ready
    candidates = frame.loc[blocked].copy()
    candidates["ticker"] = peer_command_symbols(candidates)
    candidates["peer_blocker_type"] = _labels(candidates, "peer_blocker_type").replace("", "peer_blocked")
    blocker_counts = candidates["peer_blocker_type"].value_counts().to_dict()
    top_blocker = next(iter(blocker_counts), "none")
    candidates = candidates.loc[candidates["ticker"].ne("")]
    queue_rows = 0
    if peer_mapping_queue_frame is not None:
        queue_rows = int(peer_command_symbols(peer_mapping_queue_frame).isin(candidates["ticker"]).sum())
    next_ticker = "Not available"
    next_reason = "No current peer review target."
    worklist = pd.DataFrame()
    if peer_unlock_worklist_frame is not None and not peer_unlock_worklist_frame.empty:
        worklist = peer_unlock_worklist_frame.copy()
        worklist["ticker"] = peer_command_symbols(worklist)
        worklist = worklist.loc[worklist["ticker"].isin(candidates["ticker"])].copy()
    if not worklist.empty:
        if "priority" in worklist.columns:
            worklist["priority"] = pd.to_numeric(worklist["priority"], errors="coerce").fillna(999).astype(int)
        scope_text = worklist.get("workflow_scope", pd.Series("", index=worklist.index)).fillna("").astype(str).str.lower()
        workflow_text = worklist.get("workflow_group", pd.Series("", index=worklist.index)).fillna("").astype(str).str.lower()
        active_flag = _bool_series(worklist, "in_active_universe") if "in_active_universe" in worklist.columns else pd.Series(False, index=worklist.index)
        dcf_flag = _bool_series(worklist, "dcf_ready") if "dcf_ready" in worklist.columns else pd.Series(False, index=worklist.index)
        worklist["_scope_rank"] = (~(active_flag | scope_text.str.contains("active", na=False))).astype(int)
        worklist["_dcf_rank"] = (~(dcf_flag | workflow_text.str.contains("dcf_ready|peer_valuation_unlock", regex=True, na=False))).astype(int)
        sort_columns = [column for column in ["_scope_rank", "_dcf_rank", "priority", "ticker"] if column in worklist.columns]
        worklist = worklist.sort_values(sort_columns, kind="stable") if sort_columns else worklist
        next_row = worklist.iloc[0]
        next_ticker = _format_missing(next_row.get("ticker"), "Ticker")
        next_reason = _compact_reason(
            next_row.get("next_action_summary") or next_row.get("next_peer_action") or next_row.get("missing_peer_reason"),
            max_sentences=1,
            max_chars=180,
        )
    elif not candidates.empty:
        next_row = candidates.sort_values(["peer_blocker_type", "ticker"], kind="stable").iloc[0]
        next_ticker = next_row["ticker"]
        next_reason = _compact_reason(next_row.get("next_peer_action") or next_row.get("missing_peer_reason"), max_sentences=1, max_chars=140)
    review_command = peer_source_review_command(candidates.loc[candidates["ticker"].eq(next_ticker)])
    make = peer_make_prefix()
    queue_command = f"{make} peer-mapping-queue TOP_N=25"
    next_command = f"{make} focus-peers TICKER={next_ticker}" if next_ticker != "Not available" else queue_command
    if review_command:
        next_reason = "Review the source, peer role, relationship rationale and economic comparability before deciding valuation eligibility."
    return [
        {
            "kicker": "PEER READY",
            "title": f"{int(trend_ready.sum())}/{len(frame)} ready for trend comparison",
            "body": (
                f"Trend-ready peers: {int(trend_ready.sum())}. Valuation comparison ready: {int(valuation_ready.sum())}. "
                f"DCF peer comparison ready: {int(dcf_ready.sum())}. {inspection_note}"
            ),
            "badges": ["peer workflow", "data-honest"],
            "command": inspection_command,
        },
        {
            "kicker": "TOP PEER BLOCKER",
            "title": top_blocker.replace("_", " "),
            "body": ", ".join(f"{key.replace('_', ' ')}: {value}" for key, value in list(blocker_counts.items())[:3]) or "No peer blockers reported.",
            "badges": ["specific blockers"],
            "command": (peer_source_review_command(candidates) if top_blocker == "peer_comparability_unreviewed" else None)
                       or queue_command,
        },
        {
            "kicker": "NEXT PEER TARGET",
            "title": next_ticker,
            "body": next_reason,
            "badges": ["manual research", "source-backed peers"],
            "command": review_command or next_command,
        },
        {
            "kicker": "PEER QUEUE",
            "title": f"{queue_rows} queued",
            "body": "Use capped peer worklists and import-file validation before relying on peer-relative context.",
            "badges": ["TOP_N safe", "preview first"],
            "command": queue_command,
        },
    ]
