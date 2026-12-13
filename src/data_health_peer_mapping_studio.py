from __future__ import annotations

import pandas as pd
from src.profile_context import active_readiness_inspection_route
from src.peer_mapping_source_review import peer_make_prefix

from src.data_health_summary import bool_series
from src.data_health_peer_readiness import peer_source_review_command, peer_trend_ready_mask, peer_valuation_blocked_mask


def peer_mapping_studio_summary_cards(
    peer_readiness_frame: pd.DataFrame | None,
    ticker_readiness_frame: pd.DataFrame | None = None,
) -> list[dict[str, object]]:
    inspection_command, inspection_note = active_readiness_inspection_route()
    if peer_readiness_frame is None or peer_readiness_frame.empty:
        return [
            {
                "kicker": "PEER STUDIO",
                "title": "Peer readiness not ready yet",
                "body": f"Inspect peer readiness before using the mapping studio. {inspection_note}",
                "badges": ["blocked"],
                "command": inspection_command,
            }
        ]

    frame = peer_readiness_frame.copy()
    if "ticker" in frame.columns:
        frame["ticker"] = frame["ticker"].fillna("").astype(str).str.upper().str.strip()
    if ticker_readiness_frame is not None and not ticker_readiness_frame.empty and "ticker" in ticker_readiness_frame.columns:
        readiness_columns = [
            column
            for column in ["ticker", "dcf_ready", "in_active_universe", "asset_type"]
            if column in ticker_readiness_frame.columns
        ]
        readiness = ticker_readiness_frame[readiness_columns].copy()
        readiness["ticker"] = readiness["ticker"].astype(str).str.upper().str.strip()
        frame = frame.merge(readiness, on="ticker", how="left", suffixes=("", "_ticker"))

    dcf_ready = bool_series(frame, "dcf_ready")
    blocker = frame.get("peer_blocker_type", pd.Series("", index=frame.index)).fillna("").astype(str)
    make = peer_make_prefix()
    valuation_blocked = peer_valuation_blocked_mask(frame)
    missing_mapping = valuation_blocked & blocker.eq("missing_peer_mapping")
    peer_price_missing = valuation_blocked & blocker.eq("peer_price_missing")
    peer_fundamentals_missing = valuation_blocked & blocker.eq("peer_fundamentals_missing")
    review = peer_source_review_command(frame.loc[valuation_blocked])
    review_count = int((valuation_blocked & blocker.eq("peer_comparability_unreviewed")).sum())
    held_count = int(valuation_blocked.sum())
    dcf_held_count = int((dcf_ready & valuation_blocked).sum())
    trend_ready = peer_trend_ready_mask(frame)
    active = bool_series(frame, "in_active_universe")

    return [
        {
            "kicker": "DCF PEER BLOCKERS",
            "title": f"{dcf_held_count} ticker" if dcf_held_count == 1 else f"{dcf_held_count} tickers",
            "body": "Companies with standalone DCF that still need peer mappings, comparability review or valuation inputs.",
            "badges": ["dcf-ready", "peer-blocked"],
            "command": f"{make} peer-mapping-queue TOP_N=25",
        },
        {
            "kicker": "MISSING MAPPINGS",
            "title": f"{int(missing_mapping.sum())} tickers",
            "body": f"Active-universe affected: {int((missing_mapping & active).sum())}. Add transparent mappings through peer import files and preview before apply.",
            "badges": ["manual peers", "source-backed"],
            "command": f"{make} templates",
        },
        {
            "kicker": "PEER PRICE GAPS",
            "title": f"{int(peer_price_missing.sum())} tickers",
            "body": "Mapped peers exist, but at least one peer lacks enough price rows for trend comparison.",
            "badges": ["prices", "follow-through"],
            "command": f"{make} price-history-proof-queue TOP_N=25",
        },
        {
            "kicker": "PEER FUNDAMENTALS",
            "title": f"{int(peer_fundamentals_missing.sum())} tickers",
            "body": "Mapped peers exist, but peer fundamentals are not ready for valuation comparison.",
            "badges": ["fundamentals", "valuation-blocked"],
            "command": f"{make} sec-stage-queue TOP_N=25",
        },
        {
            "kicker": "TREND POSSIBLE",
            "title": f"{int(trend_ready.sum())} tickers",
            "body": f"Peer trend comparison can be reviewed before peer valuation is fully unlocked. {inspection_note}",
            "badges": ["trend ready", "not valuation"],
            "command": inspection_command,
        },
        {
            "kicker": "ALL PEER-BLOCKED",
            "title": f"{held_count} ticker" if held_count == 1 else f"{held_count} tickers",
            "body": (
                f"Use the Peer valuation blocked filter to find {review_count} awaiting comparability review. Check each "
                "peer’s source, role, rationale and economic comparability before approving valuation use."
                if review else "The Peer valuation blocked filter isolates the final review stage. This total includes missing mappings and data."
            ),
            "badges": ["data-honest", "blocked"],
            "command": review or f"{make} imports-validate IMPORT_FILES=peers.csv",
        },
    ]
