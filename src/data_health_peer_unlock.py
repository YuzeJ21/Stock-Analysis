from __future__ import annotations

import pandas as pd
from src.data_health_peer_readiness import peer_command_symbols
from src.data_health_summary import bool_series
from src.peer_mapping_source_review import peer_import_target, peer_make_prefix, peer_preview_command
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


def peer_unlock_operator_cards(
    peer_unlock_worklist_frame: pd.DataFrame | None,
    ticker_readiness_frame: pd.DataFrame | None = None,
) -> list[dict[str, object]]:
    inspection_command, inspection_note = active_readiness_inspection_route()
    if peer_unlock_worklist_frame is None or peer_unlock_worklist_frame.empty:
        return [
            {
                "kicker": "PEER UNLOCK QUEUE",
                "title": "Peer unlock queue not ready yet",
                "body": f"Inspect the missing peer unlock queue before editing trusted peer rows. {inspection_note}",
                "badges": ["blocked"],
                "command": inspection_command,
            }
        ]

    make = peer_make_prefix()
    frame = peer_unlock_worklist_frame.copy()
    frame["ticker"] = peer_command_symbols(frame)
    frame = frame.loc[frame["ticker"].ne("")].copy()
    if frame.empty:
        return [{
            "kicker": "PEER UNLOCK QUEUE",
            "title": "Verify the tickers in the peer queue",
            "body": "No usable company symbols were found in these rows.",
            "badges": ["blocked"],
            "command": f"{make} peer-mapping-queue TOP_N=25",
        }]
    if (
        ticker_readiness_frame is not None
        and not ticker_readiness_frame.empty
        and "ticker" in frame.columns
        and "ticker" in ticker_readiness_frame.columns
    ):
        readiness_columns = [
            column
            for column in ["ticker", "asset_type", "in_active_universe", "dcf_ready", "peer_ready"]
            if column in ticker_readiness_frame.columns
        ]
        readiness = ticker_readiness_frame[readiness_columns].copy()
        readiness["ticker"] = readiness["ticker"].astype(str).str.upper().str.strip()
        frame = frame.merge(readiness, on="ticker", how="left", suffixes=("", "_readiness"))
    if "priority" in frame.columns:
        frame["priority"] = pd.to_numeric(frame["priority"], errors="coerce").fillna(999).astype(int)
    else:
        frame["priority"] = 999
    if "workflow_group" not in frame.columns:
        frame["workflow_group"] = "peer_workflow"
    if "workflow_scope" not in frame.columns:
        frame["workflow_scope"] = "unknown_scope"
    def labels(column: str) -> pd.Series:
        return frame.get(column, pd.Series("", index=frame.index)).fillna("").astype(str).str.strip().str.lower()

    monitor_proxy = (
        labels("asset_type").str.contains("etf|index|fund", na=False)
        | labels("asset_type_readiness").str.contains("etf|index|fund", na=False)
        | labels("candidate_context_state").eq("excluded")
        | labels("mapping_status").eq("excluded")
        | labels("peer_blocker_type").eq("excluded_asset_type")
        | labels("workflow_group").eq("monitor_proxy_context")
    )
    frame.loc[monitor_proxy, "workflow_group"] = "monitor_proxy_context"
    frame.loc[monitor_proxy, "workflow_scope"] = "active_universe"
    workflow_counts = frame.get("workflow_group", pd.Series("peer_workflow", index=frame.index)).fillna("peer_workflow").astype(str).value_counts()
    scope_counts = frame.get("workflow_scope", pd.Series("unknown_scope", index=frame.index)).fillna("unknown_scope").astype(str).value_counts()
    priority_counts = frame["priority"].value_counts().sort_index()
    scope_text = frame.get("workflow_scope", pd.Series("", index=frame.index)).fillna("").astype(str).str.lower()
    workflow_text = frame.get("workflow_group", pd.Series("", index=frame.index)).fillna("").astype(str).str.lower()
    active_flag = bool_series(frame, "in_active_universe") if "in_active_universe" in frame.columns else pd.Series(False, index=frame.index)
    dcf_flag = bool_series(frame, "dcf_ready") if "dcf_ready" in frame.columns else pd.Series(False, index=frame.index)
    peer_ready_flag = bool_series(frame, "peer_ready") if "peer_ready" in frame.columns else pd.Series(False, index=frame.index)
    active_rank_flag = active_flag | scope_text.str.contains("active", na=False)
    dcf_rank_flag = dcf_flag | workflow_text.str.contains("dcf_ready|peer_valuation_unlock", regex=True, na=False)
    active_queue_count = int(active_rank_flag.sum())
    dcf_ready_peer_blocked_count = int((dcf_rank_flag & ~peer_ready_flag).sum())
    ordered = frame.loc[~monitor_proxy].copy()
    if ordered.empty:
        ordered = frame.copy()
    ordered_scope_text = ordered.get("workflow_scope", pd.Series("", index=ordered.index)).fillna("").astype(str).str.lower()
    ordered_workflow_text = ordered.get("workflow_group", pd.Series("", index=ordered.index)).fillna("").astype(str).str.lower()
    ordered_active_flag = bool_series(ordered, "in_active_universe") if "in_active_universe" in ordered.columns else pd.Series(False, index=ordered.index)
    ordered_dcf_flag = bool_series(ordered, "dcf_ready") if "dcf_ready" in ordered.columns else pd.Series(False, index=ordered.index)
    ordered = ordered.assign(
        _scope_rank=(~(ordered_active_flag | ordered_scope_text.str.contains("active", na=False))).astype(int),
        _dcf_rank=(~(ordered_dcf_flag | ordered_workflow_text.str.contains("dcf_ready|peer_valuation_unlock", regex=True, na=False))).astype(int),
    )
    ordered = ordered.sort_values(
        [
            "_scope_rank",
            "_dcf_rank",
            "priority",
            "workflow_scope",
            "workflow_group",
            "ticker",
        ],
        ascending=[True, True, True, True, True, True],
        kind="stable",
    )
    top_row = ordered.iloc[0]
    top_ticker = _format_missing(top_row.get("ticker"), "Ticker")
    blocker = _format_missing(top_row.get("peer_blocker_type"), "").lower()
    group = _format_missing(top_row.get("workflow_group"), "").lower()
    mapping = blocker == "missing_peer_mapping" or (
        not blocker
        and _format_missing(top_row.get("has_peer_mapping"), "").lower() not in {"true", "yes", "1"}
        and (
            group in {"dcf_ready_peer_mapping", "price_ready_peer_mapping", "peer_mapping_after_price"}
            or _format_missing(top_row.get("unlock_stage")) == "add_source_backed_peer_mappings"
        )
    )
    if group == "monitor_proxy_context":
        command = f"{make} stock-report-md TICKER={top_ticker}"
        body = "Review the stock report for this monitor-only instrument. Peer valuation remains excluded."
    elif mapping:
        # Never reuse an earlier profile's target, validation sequence or focus command.
        command = f"{make} focus-peers TICKER={top_ticker}"
        body = (
            f"Add reviewed source-backed mappings. Input file: {peer_import_target()}. "
            "Schema fields: ticker, peer_ticker, peer_group, sector, industry, peer_role, relationship_rationale, "
            "comparability_basis, valuation_anchor_eligible, source, as_of_date. "
            f"Validate with: {peer_preview_command(top_ticker)}."
        )
    else:
        command = _format_missing(top_row.get("focus_command"), f"{make} focus-peers TICKER={top_ticker}")
        summary = _format_missing(top_row.get("next_action_summary"), _format_missing(top_row.get("next_peer_action")))
        body = _compact_reason(summary, max_sentences=1, max_chars=180)
        for key in ("next_input_file", "validation_sequence"):
            detail = _format_missing(top_row.get(key), "")
            if detail:
                body += " " + detail
    priority_text = ", ".join(f"P{int(key)}: {int(value)}" for key, value in priority_counts.head(4).items())
    workflow_text = ", ".join(f"{str(key).replace('_', ' ')}: {int(value)}" for key, value in workflow_counts.head(3).items())
    scope_text = ", ".join(f"{str(key).replace('_', ' ')}: {int(value)}" for key, value in scope_counts.head(3).items())
    cards = [
        {
            "kicker": "PEER UNLOCK QUEUE",
            "title": priority_text or f"{len(frame)} queued",
            "body": (
                f"{len(frame)} peer unlock row(s). Active-universe queue: {active_queue_count}. "
                f"DCF-ready but peer-blocked: {dcf_ready_peer_blocked_count}. Scope mix: {scope_text or 'not available'}."
            ),
            "badges": ["priority grouped", "row-limited"],
            "command": f"{make} peer-mapping-queue TOP_N=25",
        },
        {
            "kicker": "NEXT PEER ROW",
            "title": top_ticker,
            "body": body,
            "badges": ["source-backed", "preview before apply"],
            "command": command,
        },
        {
            "kicker": "WORKFLOW GROUPS",
            "title": "What kind of peer data?",
            "body": (
                f"{workflow_text or 'No workflow grouping is available yet.'} "
                "Peer trend can use mapped peer price history; peer valuation waits for source-backed peer mappings and peer valuation inputs."
            ),
            "badges": ["mapping vs metrics", "no fallback peers"],
            "command": f"{make} templates",
        },
    ]
    if monitor_proxy.any():
        monitor_row = frame.loc[monitor_proxy].sort_values(["priority", "ticker"], kind="stable").iloc[0]
        monitor_ticker = _format_missing(monitor_row.get("ticker"), "Ticker")
        cards.append(
            {
                "kicker": "MONITOR PROXIES",
                "title": f"{int(monitor_proxy.sum())} ETF/index/fund row(s)",
                "body": "These rows stay in stock-report monitoring context; peer valuation remains excluded unless trusted company-peer inputs exist.",
                "badges": ["monitor context", "dcf excluded"],
                "command": f"{make} stock-report-md TICKER={monitor_ticker}",
            }
        )
    return cards
