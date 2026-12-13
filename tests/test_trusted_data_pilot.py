import json
import sys

import pytest

from src.trusted_data_pilot import (
    build_trusted_data_pilot_evidence_rows,
    build_trusted_data_pilot_candidates,
    load_trusted_data_pilot_candidates,
    load_trusted_data_pilot_evidence_candidates,
    main as trusted_data_pilot_main,
    normalize_pilot_lane,
    pilot_evidence_row_template,
    pilot_lane_label,
    pilot_lane_runbook,
    pilot_lane_summary_rows,
    pilot_local_file_status,
    pilot_operator_decision,
    pilot_outcome_checklist_lines,
    pilot_outcome_state_guide,
    pilot_primary_missing_input,
    pilot_proof_story_lines,
    pilot_public_shortlist,
    pilot_quick_path_lines,
    pilot_rank_reason,
    pilot_rejected_report_path,
    pilot_review_path,
    pilot_review_board_row,
    pilot_secondary_locked_context,
    pilot_selection_brief,
    pilot_skip_condition,
    pilot_trusted_row_path,
    render_trusted_data_pilot_board,
    render_trusted_data_pilot_candidates,
    render_trusted_data_pilot_lane,
    render_trusted_data_pilot_packet,
    write_trusted_data_pilot_evidence,
)


def _write_text(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_sec_submission_cache(root, cik: str = "0001045810") -> None:
    _write_text(
        root / "data" / "cache" / "sec" / "submissions" / f"CIK{cik}.json",
        json.dumps(
            {
                "cik": cik.lstrip("0"),
                "name": "CREDO TECHNOLOGY GROUP HOLDING LTD",
                "sic": "3674",
                "sicDescription": "Semiconductors and Related Devices",
                "fiscalYearEnd": "0429",
                "tickers": ["CRDO"],
                "exchanges": ["Nasdaq"],
                "filings": {
                    "recent": {
                        "accessionNumber": ["0000950170-26-000123"],
                        "filingDate": ["2026-06-16"],
                        "reportDate": ["2026-04-29"],
                        "primaryDocument": ["crdo-20260429.htm"],
                        "form": ["10-K"],
                    }
                },
            }
        ),
    )


def _write_sec_filing_document_cache(root, cik: str = "0001045810") -> None:
    _write_text(
        root
        / "data"
        / "cache"
        / "sec"
        / "filing_documents"
        / f"CIK{cik}"
        / "000095017026000123"
        / "crdo-20260429.htm",
        """
        <html>
          <ix:nonFraction name="dei:EntityCommonStockSharesOutstanding"
            contextRef="shares-context" unitRef="shares">245,000,000</ix:nonFraction>
        </html>
        """,
    )


def test_empty_candidate_builders_do_not_require_a_proof_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "default")

    def _unexpected_resolver():
        raise AssertionError("empty candidate builders must not resolve a proof profile")

    monkeypatch.setattr(
        "src.trusted_data_pilot.resolve_readiness_proof_profile",
        _unexpected_resolver,
    )

    candidates = build_trusted_data_pilot_candidates([], [], [], top_n=0)
    evidence_candidates = load_trusted_data_pilot_evidence_candidates(root=tmp_path, top_n=0)

    assert candidates == []
    assert evidence_candidates == []


def test_trusted_data_pilot_candidates_prioritize_active_company_blockers():
    readiness_rows = [
        {"ticker": "META", "asset_type": "company", "in_active_universe": "True"},
        {"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"},
        {"ticker": "APLD", "asset_type": "company", "in_active_universe": "False"},
        {"ticker": "SPAC", "name": "Example Acquisition Corp.", "asset_type": "company", "in_active_universe": "False"},
        {"ticker": "QQQ", "asset_type": "etf", "in_active_universe": "True"},
        {"ticker": "SMH", "asset_type": "etf", "in_active_universe": "True"},
    ]
    fundamentals_rows = [
        {
            "ticker": "APLD",
            "priority": "1",
            "dcf_ready": "False",
            "missing_required_for_dcf": "free_cash_flow, revenue",
            "focus_command": "make focus-fundamentals TICKER=APLD",
        },
        {
            "ticker": "META",
            "priority": "1",
            "dcf_ready": "False",
            "missing_required_for_dcf": "shares_outstanding",
            "focus_command": "make focus-fundamentals TICKER=META",
        },
        {
            "ticker": "SPAC",
            "priority": "1",
            "dcf_ready": "False",
            "missing_required_for_dcf": "free_cash_flow",
            "focus_command": "make focus-fundamentals TICKER=SPAC",
        },
    ]
    peer_rows = [
        {
            "ticker": "QQQ",
            "priority": "1",
            "peer_blocker_type": "missing_peer_mapping",
            "missing_peer_reason": "needs at least 2 source-backed peer mappings",
            "focus_command": "make focus-peers TICKER=QQQ",
        },
        {
            "ticker": "SMH",
            "priority": "1",
            "peer_blocker_type": "missing_peer_mapping",
            "missing_peer_reason": "needs at least 2 source-backed peer mappings",
            "focus_command": "make focus-peers TICKER=SMH",
        },
        {
            "ticker": "CRDO",
            "priority": "2",
            "peer_blocker_type": "peer_fundamentals_missing",
            "missing_peer_reason": "peer trend comparison ready; peer valuation still requires peer_valuation_ready",
            "next_action_summary": "Add trusted peer fundamentals before showing peer valuation conclusions.",
            "focus_command": "make focus-peers TICKER=CRDO",
            "validation_sequence": "make focus-fundamentals TICKER=<peer> -> make imports-validate",
        },
    ]

    candidates = build_trusted_data_pilot_candidates(
        fundamentals_rows,
        peer_rows,
        readiness_rows,
        top_n=10,
    )

    assert [candidate.ticker for candidate in candidates] == ["CRDO", "META", "APLD"]
    assert candidates[0].lane == "peer_valuation_inputs"
    assert candidates[1].lane == "fundamentals_dcf"
    assert all(candidate.ticker not in {"QQQ", "SMH"} for candidate in candidates)
    assert all(candidate.ticker != "SPAC" for candidate in candidates)


def test_trusted_data_pilot_candidates_skip_currently_dcf_ready_fundamentals_rows():
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "AAPG",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "free_cash_flow, revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=AAPG",
            },
            {
                "ticker": "AARD",
                "priority": "2",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=AARD",
            },
        ],
        [],
        [
            {
                "ticker": "AAPG",
                "asset_type": "company",
                "in_active_universe": "False",
                "fundamentals_ready": "True",
                "dcf_ready": "True",
            },
            {
                "ticker": "AARD",
                "asset_type": "company",
                "in_active_universe": "False",
                "fundamentals_ready": "False",
                "dcf_ready": "False",
            },
        ],
        top_n=10,
    )

    assert [candidate.ticker for candidate in candidates] == ["AARD"]
    assert candidates[0].lane == "fundamentals_dcf"


def test_trusted_data_pilot_candidates_honor_ticker_filter():
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            },
            {
                "ticker": "APLD",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=APLD",
            },
        ],
        [],
        [
            {"ticker": "META", "asset_type": "company", "in_active_universe": "True"},
            {"ticker": "APLD", "asset_type": "company", "in_active_universe": "False"},
        ],
        tickers="META",
        top_n=10,
    )

    assert [candidate.ticker for candidate in candidates] == ["META"]


def test_pilot_lane_label_translates_internal_codes_for_visitors():
    assert pilot_lane_label("fundamentals_dcf") == "Fundamentals / DCF proof path"
    assert pilot_lane_label("peer_mapping") == "Peer mapping proof path"
    assert pilot_lane_label("peer_valuation_inputs") == "Peer valuation inputs proof path"
    assert pilot_lane_label("optional_context_locked") == "Optional context proof path"
    assert pilot_lane_label("price_coverage") == "Price coverage dry-run path"
    assert pilot_lane_label("unexpected") == "Trusted-data proof path"


def test_normalize_pilot_lane_accepts_group_aliases():
    assert normalize_pilot_lane("dcf") == "fundamentals_dcf"
    assert normalize_pilot_lane("peers") == "peer_mapping"
    assert normalize_pilot_lane("peer-valuation") == "peer_valuation_inputs"
    assert normalize_pilot_lane("optional") == "optional_context_locked"
    assert normalize_pilot_lane("prices") == "price_coverage"


def test_pilot_lane_runbook_keeps_price_dry_run_separate_from_trusted_rows():
    price = pilot_lane_runbook("price")
    optional = pilot_lane_runbook("earnings")

    assert price.status == "safe_to_batch_dry_run"
    assert price.next_safe_command == "make price-refresh-loop DRY_RUN=1 MAX_CANDIDATES=3500 TOP_N=100 PROVIDER=auto"
    assert "Run make price-refresh-loop DRY_RUN=1" in " ".join(price.ordered_steps)
    assert "imports-apply" not in price.next_safe_command
    assert optional.status == "locked"
    assert "Manual/optional lane" in optional.locked_manual_note


def test_pilot_review_path_separates_review_from_validate_apply_steps():
    path = (
        "make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU -> "
        "make imports-validate -> make imports-preview -> make imports-apply"
    )

    rendered = pilot_review_path(path)

    assert rendered == "make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU"
    assert "imports-validate" not in rendered
    assert pilot_review_path("") == "make trusted-data-pilot-candidates TOP_N=10"


def test_pilot_trusted_row_path_points_to_lane_specific_local_inputs():
    fundamentals = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    peers = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs source-backed peer mappings",
                "focus_command": "make focus-peers TICKER=MU",
            }
        ],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
    )[0]

    assert pilot_trusted_row_path(fundamentals) == "data/staged/fundamentals/ or data/imports/fundamentals.csv"
    assert pilot_trusted_row_path(peers) == "data/imports/peers.csv plus reviewed peer price/fundamentals rows when needed"
    assert pilot_rejected_report_path(fundamentals) == "data/rejected/fundamentals_import_rejected.csv"
    assert pilot_rejected_report_path(peers) == "data/rejected/peers_import_rejected.csv"


def test_pilot_local_file_status_surfaces_reviewable_file_state(tmp_path):
    fundamentals = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    peers = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs source-backed peer mappings",
                "focus_command": "make focus-peers TICKER=MU",
            }
        ],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    _write_text(tmp_path / "data" / "imports" / "fundamentals.csv", "ticker,revenue\nCRDO,1\nMETA,2\n")
    _write_text(tmp_path / "data" / "imports" / "peers.csv", "ticker,peer_ticker,source\nMU,NVDA,source note\n")
    _write_text(tmp_path / "data" / "staged" / "fundamentals" / "crdo.csv", "ticker,revenue\nCRDO,1\n")
    _write_text(tmp_path / "data" / "rejected" / "fundamentals_import_rejected.csv", "source_file,source_row,ticker,rejection_reason\n")

    fundamentals_status = pilot_local_file_status(fundamentals, root=tmp_path).lower()
    peer_status = pilot_local_file_status(peers, root=tmp_path).lower()

    assert "fundamentals import 2 data row(s)" in fundamentals_status
    assert "staged fundamentals 1 file(s)" in fundamentals_status
    assert "rejected-row report present" in fundamentals_status
    assert "file presence is not proof" in fundamentals_status
    assert "rows still require source review" in fundamentals_status
    assert "peer import 1 data row(s)" in peer_status
    assert "rejected-row report missing" in peer_status
    assert "file presence is not proof" in peer_status
    assert "source-backed relationship review" in peer_status
    assert "buy" not in fundamentals_status + peer_status
    assert "sell" not in fundamentals_status + peer_status


def test_trusted_data_pilot_evidence_rows_record_before_state_without_claiming_unlock(tmp_path):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    _write_text(
        tmp_path / "outputs" / "stock_reports" / "crdo.md",
        "# CRDO\n\n## At A Glance\n- Mode: `Price/setup review only`.\n",
    )

    rows = build_trusted_data_pilot_evidence_rows([candidate], root=tmp_path)

    assert rows[0]["ticker"] == "CRDO"
    assert rows[0]["pilot_lane"] == "Fundamentals / DCF proof path"
    assert rows[0]["before_mode"] == "Price/setup review only"
    assert rows[0]["after_mode"] == "pending rebuilt report after trusted rows"
    assert rows[0]["outcome_state"] == "still_blocked"
    assert rows[0]["current_outcome"] == "still blocked or unproven until rebuilt readiness changes"
    assert rows[0]["changed_inputs"] == "revenue, free-cash-flow margin"
    assert rows[0]["review_command"] == "make focus-fundamentals TICKER=CRDO"
    proof = rows[0]["proof_command"]
    assert proof.startswith("make readiness-snapshot PROFILE=default")
    assert "make imports-validate IMPORT_TICKERS=CRDO" in proof
    assert "make imports-preview IMPORT_TICKERS=CRDO" in proof
    assert "make imports-apply IMPORT_TICKERS=CRDO" in proof
    assert "make reviewed-batch-compare PROFILE=default LANE=fundamentals" in proof
    assert proof.endswith("make stock-report-md TICKER=CRDO")
    assert rows[0]["report_path"] == "outputs/stock_reports/crdo.md"
    rendered = " ".join(rows[0].values()).lower()
    assert "placeholder" not in rendered
    assert "price target" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_trusted_data_pilot_evidence_records_supported_fundamentals_rebuild(tmp_path):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.previous.csv",
        "ticker,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready\n"
        "CRDO,True,True,False,False,False\n",
    )
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready\n"
        "CRDO,True,True,True,True,False\n",
    )
    _write_text(
        tmp_path / "outputs" / "stock_reports" / "crdo.md",
        "# CRDO\n\n## At A Glance\n- Mode: `DCF-ready review`.\n",
    )

    rows = build_trusted_data_pilot_evidence_rows([candidate], root=tmp_path)

    assert rows[0]["before_mode"] == "Price/setup review only"
    assert rows[0]["after_mode"] == "DCF-ready review"
    assert rows[0]["outcome_state"] == "supported"
    assert rows[0]["current_outcome"] == "supported by rebuilt readiness and regenerated report"
    assert rows[0]["changed_inputs"] == "revenue, free-cash-flow margin"
    assert rows[0]["still_blocked_reason"] == "Resolved by source-backed rebuild: revenue, free-cash-flow margin"
    rendered = " ".join(rows[0].values()).lower()
    assert "price target" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_trusted_data_pilot_evidence_records_supported_peer_rebuild(tmp_path):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "MU",
                "priority": "2",
                "dcf_ready": "True",
                "has_peer_mapping": "True",
                "peer_ready": "False",
                "missing_required_for_peer_relative": "peer fundamentals or peer price/market-cap context",
                "focus_command": "make focus-fundamentals TICKER=SNDK",
            }
        ],
        [],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.previous.csv",
        "ticker,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready\n"
        "MU,True,True,True,True,False\n",
    )
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready\n"
        "MU,True,True,True,True,True\n",
    )
    _write_text(
        tmp_path / "data" / "reports" / "peer_readiness_report.csv",
        "ticker,peer_valuation_ready,peer_valuation_comparison_ready,"
        "peer_count,peer_valuation_ready_count,peer_valuation_anchor_eligible_count,peer_valuation_anchor_blockers\n"
        "MU,True,True,2,2,2,\n",
    )
    _write_text(
        tmp_path / "outputs" / "stock_reports" / "mu.md",
        "# MU\n\n## At A Glance\n- Mode: `DCF-ready review`.\n",
    )

    rows = build_trusted_data_pilot_evidence_rows([candidate], root=tmp_path)

    assert rows[0]["before_mode"] == "Standalone DCF review"
    assert rows[0]["after_mode"] == "DCF-ready review"
    assert rows[0]["outcome_state"] == "supported"
    assert rows[0]["current_outcome"] == "supported by rebuilt readiness and regenerated report"
    assert rows[0]["changed_inputs"] == "peer fundamentals or peer price/market-cap context"
    assert rows[0]["still_blocked_reason"] == "Resolved by source-backed rebuild: peer fundamentals or peer price/market-cap context"
    rendered = " ".join(rows[0].values()).lower()
    assert "price target" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


@pytest.mark.parametrize("legacy_flags", ["False,False", "True,True"])
def test_peer_valuation_input_evidence_requires_peer_valuation_readiness(tmp_path, legacy_flags):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "2",
                "dcf_ready": "True",
                "has_peer_mapping": "True",
                "peer_ready": "False",
                "missing_required_for_peer_relative": "peer trend comparison ready; peer valuation still requires peer_valuation_ready",
                "focus_command": "make focus-fundamentals TICKER=ALAB",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready\n"
        "CRDO,True,True,True,True,True\n",
    )
    _write_text(
        tmp_path / "data" / "reports" / "peer_readiness_report.csv",
        "ticker,peer_ready,peer_trend_comparison_ready,peer_valuation_ready,peer_valuation_comparison_ready\n"
        f"CRDO,True,True,{legacy_flags}\n",
    )
    _write_text(
        tmp_path / "outputs" / "stock_reports" / "crdo.md",
        "# CRDO\n\n## At A Glance\n- Mode: `DCF-ready review`.\n",
    )

    rows = build_trusted_data_pilot_evidence_rows([candidate], root=tmp_path)

    assert rows[0]["pilot_lane"] == "Peer valuation inputs proof path"
    assert rows[0]["after_mode"] == "pending rebuilt report after trusted rows"
    assert rows[0]["outcome_state"] == "still_blocked"
    assert rows[0]["changed_inputs"] == "peer valuation readiness"
    assert "peer valuation readiness" in rows[0]["still_blocked_reason"]


def test_evidence_loader_preserves_completed_fundamentals_pilot_for_selected_ticker(tmp_path):
    _write_text(
        tmp_path / "outputs" / "fundamentals_peer_worklist.csv",
        "priority,ticker,has_prices,has_fundamentals,dcf_ready,peer_ready,missing_required_for_dcf,missing_required_for_peer_relative,recommended_action,target_file,focus_command,example_command,import_guidance,credential_env,credential_present,fallback_command,fallback_guidance\n"
        "4,CRDO,True,True,True,False,,peer trend comparison ready,Add peer inputs.,data/imports/fundamentals.csv,make focus-fundamentals TICKER=ALAB,make sec-stage TICKERS=ALAB,Review rows.,SEC_USER_AGENT,True,make templates,Manual fallback.\n",
    )
    _write_text(tmp_path / "outputs" / "peer_unlock_worklist.csv", "ticker,peer_blocker_type,missing_peer_reason,focus_command\n")
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.previous.csv",
        "ticker,asset_type,in_active_universe,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready,missing_data\n"
        'CRDO,company,True,True,True,False,False,False,"dcf: revenue, fcf_margin; earnings: trusted local CSV input"\n',
    )
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready,missing_data\n"
        'CRDO,company,True,True,True,True,True,False,"peers: peer trend comparison ready; peer valuation still requires peer_valuation_ready"\n',
    )
    _write_text(
        tmp_path / "outputs" / "stock_reports" / "crdo.md",
        "# CRDO\n\n## At A Glance\n- Mode: `DCF-ready review`.\n",
    )

    candidates = load_trusted_data_pilot_evidence_candidates(root=tmp_path, tickers="CRDO")
    rows = build_trusted_data_pilot_evidence_rows(candidates, root=tmp_path)

    assert len(candidates) == 1
    assert candidates[0].lane == "fundamentals_dcf"
    assert candidates[0].missing_input == "revenue, fcf_margin"
    assert rows[0]["pilot_lane"] == "Fundamentals / DCF proof path"
    assert rows[0]["before_mode"] == "Price/setup review only"
    assert rows[0]["after_mode"] == "DCF-ready review"
    assert rows[0]["outcome_state"] == "supported"
    assert rows[0]["current_outcome"] == "supported by rebuilt readiness and regenerated report"


def test_evidence_loader_preserves_completed_peer_pilot_for_selected_ticker(tmp_path):
    _write_text(
        tmp_path / "outputs" / "fundamentals_peer_worklist.csv",
        "priority,ticker,has_prices,has_fundamentals,dcf_ready,peer_ready,missing_required_for_dcf,missing_required_for_peer_relative,recommended_action,target_file,focus_command,example_command,import_guidance,credential_env,credential_present,fallback_command,fallback_guidance\n",
    )
    _write_text(tmp_path / "outputs" / "peer_unlock_worklist.csv", "ticker,peer_blocker_type,missing_peer_reason,focus_command\n")
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.previous.csv",
        "ticker,asset_type,in_active_universe,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready,missing_data\n"
        'MU,company,True,True,True,True,True,False,"peers: peer fundamentals or peer price/market-cap context; earnings: trusted local CSV input"\n',
    )
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready,missing_data\n"
        'MU,company,True,True,True,True,True,True,"earnings: trusted local CSV input; analyst_estimates: trusted local CSV input"\n',
    )
    _write_text(
        tmp_path / "data" / "reports" / "peer_readiness_report.csv",
        "ticker,sample_peers,peer_ready,peer_valuation_ready,peer_valuation_comparison_ready,"
        "peer_count,peer_valuation_ready_count,peer_valuation_anchor_eligible_count,peer_valuation_anchor_blockers\n"
        "MU,\"SNDK, WDC\",True,True,True,2,2,2,\n",
    )
    _write_text(
        tmp_path / "outputs" / "stock_reports" / "mu.md",
        "# MU\n\n## At A Glance\n- Mode: `DCF-ready review`.\n",
    )

    candidates = load_trusted_data_pilot_evidence_candidates(root=tmp_path, tickers="MU")
    rows = build_trusted_data_pilot_evidence_rows(candidates, root=tmp_path)

    assert len(candidates) == 1
    assert candidates[0].lane == "peer_valuation_inputs"
    assert candidates[0].missing_input == "verified mapped-peer price history and SEC fundamentals for SNDK, WDC"
    assert rows[0]["pilot_lane"] == "Peer valuation inputs proof path"
    assert rows[0]["before_mode"] == "Standalone DCF review"
    assert rows[0]["after_mode"] == "DCF-ready review"
    assert rows[0]["outcome_state"] == "supported"
    assert rows[0]["current_outcome"] == "supported by rebuilt readiness and regenerated report"


def test_write_trusted_data_pilot_evidence_writes_csv_ledger(tmp_path):
    candidate = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "peer_price_missing",
                "missing_peer_reason": "peer price missing",
                "focus_command": "make focus-peers TICKER=MU",
            }
        ],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    _write_text(
        tmp_path / "outputs" / "stock_reports" / "mu.md",
        "# MU\n\n## At A Glance\n- Mode: `Standalone DCF review`\n",
    )

    output_path = write_trusted_data_pilot_evidence(
        [candidate],
        root=tmp_path,
        output_path=tmp_path / "outputs" / "trusted_data_pilot_evidence.csv",
    )

    written = output_path.read_text(encoding="utf-8")
    assert output_path.exists()
    assert "ticker,pilot_lane,scope,before_mode,after_mode,outcome_state" in written
    assert "MU,Peer valuation inputs proof path,active universe,Standalone DCF review,pending rebuilt report after trusted rows,still_blocked" in written
    assert "pending rebuilt report after trusted rows" in written


def test_pilot_rank_reason_explains_queue_position_without_new_data():
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]

    reason = pilot_rank_reason(candidate)

    assert reason == "active-universe public-demo name; fundamentals / dcf proof path; priority 1; missing revenue, free-cash-flow margin."
    assert "price target" not in reason.lower()
    assert "recommend" not in reason.lower()


def test_pilot_operator_decision_keeps_each_lane_data_honest():
    fundamentals = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]
    peer_candidates = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs source-backed peer mappings",
                "focus_command": "make focus-peers TICKER=MU",
            },
            {
                "ticker": "NVDA",
                "priority": "2",
                "peer_blocker_type": "peer_fundamentals_missing",
                "missing_peer_reason": "peer valuation needs peer fundamentals",
                "focus_command": "make focus-peers TICKER=NVDA",
            },
        ],
        [
            {"ticker": "MU", "asset_type": "company", "in_active_universe": "True"},
            {"ticker": "NVDA", "asset_type": "company", "in_active_universe": "True"},
        ],
        top_n=10,
    )

    rendered = " ".join(
        [
            pilot_operator_decision(fundamentals),
            pilot_operator_decision(peer_candidates[0]),
            pilot_operator_decision(peer_candidates[1]),
        ]
    ).lower()

    assert "trusted sec or manual fundamentals rows" in rendered
    assert "source-backed peer relationships" in rendered
    assert "sector or industry similarity is research context" in rendered
    assert "mapped peers also have trusted peer valuation inputs" in rendered
    assert "keep peer valuation blocked" in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_pilot_evidence_row_template_is_copyable_and_data_honest():
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
    )[0]

    row = pilot_evidence_row_template(candidate)

    assert row.startswith(
        "CRDO | before: run report | after: rerun report | "
        "outcome_state: supported/candidate_context_only/still_blocked/skipped/excluded | revenue, free-cash-flow margin |"
    )
    assert "make imports-validate IMPORT_TICKERS=CRDO && make imports-preview IMPORT_TICKERS=CRDO && make imports-apply IMPORT_TICKERS=CRDO" in row
    assert "outputs/stock_reports/crdo.md" in row
    assert "keep visible if source proof is unavailable or readiness remains blocked" in row
    assert "fcf_margin" not in row
    assert "buy" not in row.lower()
    assert "sell" not in row.lower()


def test_pilot_primary_missing_input_separates_secondary_optional_context():
    candidate = build_trusted_data_pilot_candidates(
        [],
        [],
        [
            {
                "ticker": "MU",
                "asset_type": "company",
                "in_active_universe": "True",
                "peer_ready": "False",
                "missing_data": "peers: needs at least 2 peers with momentum-ready price history; earnings: trusted local CSV input; analyst_estimates: trusted local CSV input",
                "next_action": "make focus-peers TICKER=MU",
            }
        ],
        top_n=10,
    )[0]

    assert pilot_primary_missing_input(candidate) == "peers: needs at least 2 peers with momentum-ready price history"
    assert pilot_secondary_locked_context(candidate) == "earnings: trusted local CSV input; analyst estimates: trusted local CSV input"
    assert pilot_rank_reason(candidate).endswith(
        "missing peers: needs at least 2 peers with momentum-ready price history."
    )
    assert pilot_evidence_row_template(candidate).startswith(
        "MU | before: run report | after: rerun report | outcome_state: supported/candidate_context_only/still_blocked/skipped/excluded | "
        "peers: needs at least 2 peers with momentum-ready price history |"
    )


def test_pilot_primary_missing_input_promotes_peer_valuation_blocker_over_ready_trend_context():
    candidate = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "CRDO",
                "priority": "2",
                "peer_blocker_type": "peer_fundamentals_missing",
                "missing_peer_reason": "peer trend comparison ready; peer valuation still requires peer_valuation_ready",
                "focus_command": "make focus-peers TICKER=CRDO",
            }
        ],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]

    assert pilot_primary_missing_input(candidate) == "peer valuation readiness"
    assert pilot_secondary_locked_context(candidate) == ""
    assert "peer trend comparison ready" not in pilot_evidence_row_template(candidate)


def test_pilot_review_board_row_makes_continue_skip_and_evidence_explicit():
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [],
        [{"ticker": "META", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]

    row = pilot_review_board_row(candidate)
    rendered = row.lower()

    assert "meta: continue if source proof exists" in rendered
    assert "skip for now if trusted sec or manual fundamentals rows are not reviewable" in rendered
    assert "make trusted-data-pilot-packet ticker=meta" in rendered
    assert "evidence row:" in rendered
    assert "outputs/stock_reports/meta.md" in rendered
    assert "placeholder" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_pilot_skip_condition_is_lane_specific():
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
            }
        ],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs source-backed peer mappings",
            },
        ],
        [
            {"ticker": "META", "asset_type": "company", "in_active_universe": "True"},
            {"ticker": "MU", "asset_type": "company", "in_active_universe": "True"},
        ],
        top_n=10,
    )

    rendered = " ".join(pilot_skip_condition(candidate) for candidate in candidates).lower()

    assert "trusted sec or manual fundamentals rows are not reviewable" in rendered
    assert "peer relationships cannot be supported by a source note" in rendered
    assert "placeholder" not in rendered


def test_pilot_selection_brief_explains_how_to_choose_small_pilot():
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs source-backed peer mappings",
                "focus_command": "make focus-peers TICKER=MU",
            }
        ],
        [
            {"ticker": "META", "asset_type": "company", "in_active_universe": "True"},
            {"ticker": "MU", "asset_type": "company", "in_active_universe": "True"},
        ],
        top_n=10,
    )

    brief = "\n".join(pilot_selection_brief(candidates))

    assert "choose 5-10 operating companies only when you can review source proof" in brief
    assert "2 active-universe candidate(s)" in brief
    assert "Fundamentals / DCF proof path: 1" in brief
    assert "Peer mapping proof path: 1" in brief
    assert "make trusted-data-pilot TICKERS=MU,META TOP_N=2" in brief
    assert "after choosing active/demo names" in brief
    assert "No broad-universe overflow is needed for the first pilot shortlist." in brief
    assert "before report, lane review, trusted source row" in brief
    assert "keep that ticker blocked and move to the next candidate" in brief
    assert "placeholder" in brief
    assert "recommend" not in brief.lower()


def test_pilot_public_shortlist_prefers_active_and_demo_names_before_broad_fillers(tmp_path):
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "AAPG",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=AAPG",
            },
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            },
            {
                "ticker": "AARD",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=AARD",
            },
        ],
        [],
        [
            {"ticker": "AAPG", "asset_type": "company", "in_active_universe": "False"},
            {"ticker": "META", "asset_type": "company", "in_active_universe": "True"},
            {"ticker": "AARD", "asset_type": "company", "in_active_universe": "False"},
        ],
        top_n=10,
    )

    shortlist = pilot_public_shortlist(candidates)
    brief = "\n".join(pilot_selection_brief(candidates))
    _write_text(tmp_path / "data" / "imports" / "fundamentals.csv", "ticker,revenue\nMETA,1\n")
    _write_text(tmp_path / "data" / "rejected" / "fundamentals_import_rejected.csv", "source_file,source_row,ticker,rejection_reason\n")

    rendered = render_trusted_data_pilot_candidates(candidates, root=tmp_path)

    assert [candidate.ticker for candidate in candidates] == ["META", "AAPG", "AARD"]
    assert [candidate.ticker for candidate in shortlist] == ["META"]
    assert "Suggested pilot command after choosing active/demo names: make trusted-data-pilot TICKERS=META TOP_N=1" in brief
    assert "Optional broad-universe overflow: AAPG, AARD; use only after source proof exists." in brief
    assert "move to the next active/demo candidate: make trusted-data-pilot TICKERS=META TOP_N=1" in rendered
    assert "make trusted-data-pilot TICKERS=META,AAPG,AARD TOP_N=3" not in rendered


def test_pilot_selection_brief_handles_empty_queue_without_forcing_data():
    brief = "\n".join(pilot_selection_brief([]))

    assert "no company candidates matched" in brief
    assert "do not force a pilot" in brief
    assert "before importing rows" in brief


def test_pilot_quick_path_lines_show_first_action_before_detailed_evidence():
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [],
        [{"ticker": "META", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )

    quick_path = "\n".join(pilot_quick_path_lines(candidates))

    assert "Shortlist: META." in quick_path
    assert "Start with one packet: make trusted-data-pilot-packet TICKER=META" in quick_path
    assert "Review its lane: make sec-stage-queue TOP_N=25 -> make focus-fundamentals TICKER=META" in quick_path
    review_line = next(line for line in quick_path.splitlines() if line.startswith("Review its lane:"))
    assert "imports-validate" not in review_line
    assert "imports-preview" not in review_line
    assert "imports-apply" not in review_line
    assert "Trusted input target: data/staged/fundamentals/ or data/imports/fundamentals.csv" in quick_path
    assert "Stop if source proof is unavailable: keep META visibly blocked" in quick_path
    assert "Evidence required:" not in quick_path


def test_pilot_quick_path_lines_empty_queue_routes_to_project_status():
    quick_path = "\n".join(pilot_quick_path_lines([]))

    assert "Quick path: no company pilot is available from the current filters." in quick_path
    assert "Next command: make project-status" in quick_path
    assert "make provider-setup-checklist" in quick_path
    assert "trusted-data-pilot-candidates TOP_N=10 after rebuilding readiness outputs" not in quick_path


def test_pilot_proof_story_lines_explain_loop_without_claiming_data_changed():
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]

    story = "\n".join(pilot_proof_story_lines(candidate))

    assert "snapshot current readiness and generate a before report" in story
    assert "review CRDO in the Fundamentals / DCF proof path" in story
    assert "validate, preview, and check rejected rows" in story
    assert "only the rebuilt report can prove the lane changed" in story
    assert "keep the blocker visible and move to the next candidate" in story
    assert "buy" not in story.lower()
    assert "sell" not in story.lower()
    assert "recommend" not in story.lower()


def test_pilot_outcome_checklist_keeps_supported_blocked_and_skip_states_clear():
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]

    rendered = "\n".join(pilot_outcome_checklist_lines(candidate)).lower()

    assert "supported: crdo moves forward only if rebuilt readiness and the regenerated report show the lane is ready" in rendered
    assert "still blocked: keep revenue visible" in rendered
    assert "skip: if source proof is unavailable" in rendered
    assert "placeholder rows" in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered
    assert "recommend" not in rendered


def test_pilot_outcome_state_guide_names_durable_states_without_unlock_claims():
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]

    guide = pilot_outcome_state_guide(candidate).lower()

    assert "supported means rebuilt readiness and the regenerated report prove the lane changed" in guide
    assert "still_blocked means validation failed" in guide
    assert "skipped means source proof was unavailable for crdo" in guide
    assert "excluded means the ticker is not an operating-company pilot target" in guide
    assert "buy" not in guide
    assert "sell" not in guide
    assert "recommend" not in guide


def test_render_trusted_data_pilot_candidates_is_read_only_and_actionable(tmp_path):
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [],
        [{"ticker": "META", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )

    _write_text(tmp_path / "data" / "imports" / "fundamentals.csv", "ticker,revenue\nMETA,1\n")
    _write_text(tmp_path / "data" / "rejected" / "fundamentals_import_rejected.csv", "source_file,source_row,ticker,rejection_reason\n")

    rendered = render_trusted_data_pilot_candidates(candidates, root=tmp_path)

    assert "Read-only: this command ranks current local blockers" in rendered
    assert "does not refresh, import, edit CSVs, or change readiness outputs" in rendered
    assert "Pilot lanes are plain-English proof paths" in rendered
    assert "How to choose the pilot:" in rendered
    assert "Quick path:" in rendered
    assert "Shortlist: META." in rendered
    assert "Start with one packet: make trusted-data-pilot-packet TICKER=META" in rendered
    assert "What the proof loop proves:" in rendered
    assert "Baseline: snapshot current readiness and generate a before report so the starting mode is visible." in rendered
    assert "Source proof: review META in the Fundamentals / DCF proof path and add rows only when the source evidence is trusted." in rendered
    assert "Rebuild: rerun readiness and the stock report; only the rebuilt report can prove the lane changed." in rendered
    assert "How to read the outcome:" in rendered
    assert "Supported: META moves forward only if rebuilt readiness and the regenerated report show the lane is ready." in rendered
    assert "Still blocked: keep shares outstanding visible when validation fails, rejected rows appear, or the report remains locked." in rendered
    assert "Skip: if source proof is unavailable, do not apply placeholder rows; move to the next shortlisted company." in rendered
    assert "Outcome states: supported means rebuilt readiness and the regenerated report prove the lane changed" in rendered
    assert "still_blocked means validation failed" in rendered
    assert "skipped means source proof was unavailable for META" in rendered
    assert "excluded means the ticker is not an operating-company pilot target" in rendered
    assert rendered.index("Quick path:") < rendered.index("What the proof loop proves:") < rendered.index("How to read the outcome:") < rendered.index("Compact review board:")
    assert rendered.index("Quick path:") < rendered.index("Compact review board:")
    assert "Compact review board:" in rendered
    assert "Detailed review board:" not in rendered
    assert "META: Fundamentals / DCF proof path; missing input: shares outstanding; packet make trusted-data-pilot-packet TICKER=META; skip if source proof is unavailable." in rendered
    assert "META: continue if source proof exists" not in rendered
    assert "Skip for now if trusted SEC or manual fundamentals rows are not reviewable." not in rendered
    assert "evidence row: META | before: run report | after: rerun report" not in rendered
    assert "Pilot selection rule: choose 5-10 operating companies only when you can review source proof" in rendered
    assert "Suggested pilot command after choosing active/demo names: make trusted-data-pilot TICKERS=META TOP_N=1" in rendered
    assert "No broad-universe overflow is needed for the first pilot shortlist." in rendered
    assert "Useful pilot win: before report, lane review, trusted source row" in rendered
    assert "1. META - Fundamentals / DCF proof path" not in rendered
    assert "Need local proof detail? Rerun with `make trusted-data-pilot-candidates TOP_N=10 VERBOSE=1`." in rendered
    assert "Rank reason: active-universe public-demo name; fundamentals / dcf proof path; priority 1; missing shares outstanding." not in rendered
    assert "Next decision: Choose this company only if you can review trusted SEC or manual fundamentals rows" not in rendered
    assert (
        "Decision gate: continue only if you have trusted SEC or manual fundamentals rows for the missing DCF fields"
        not in rendered
    )
    assert "Decision gate: Decision gate:" not in rendered
    assert "do not apply placeholder rows just to make the report look complete" not in rendered
    assert "fundamentals_dcf" not in rendered
    assert "Packet command: make trusted-data-pilot-packet TICKER=META" not in rendered
    assert "Lane check: make focus-fundamentals TICKER=META" not in rendered
    assert "Review path: make sec-stage-queue TOP_N=25 -> make focus-fundamentals TICKER=META" not in rendered
    assert "Trusted row target: data/staged/fundamentals/ or data/imports/fundamentals.csv" not in rendered
    assert "Trusted input target: data/staged/fundamentals/ or data/imports/fundamentals.csv" in rendered
    assert "Local file status: fundamentals import 1 data row(s); staged fundamentals missing; rejected-row report present." not in rendered
    assert "Validate/apply only reviewed rows: make imports-validate IMPORT_TICKERS=META && make imports-preview IMPORT_TICKERS=META && make imports-apply IMPORT_TICKERS=META" not in rendered
    assert "5. Validate and preview first: make imports-validate IMPORT_TICKERS=META && make imports-preview IMPORT_TICKERS=META" in rendered
    assert "7. Apply only if the gate passes: make imports-apply IMPORT_TICKERS=META" in rendered
    assert "2. make trusted-data-pilot-packet TICKER=META" in rendered
    assert "3. Review the lane blocker: make sec-stage-queue TOP_N=25 -> make focus-fundamentals TICKER=META" in rendered
    review_step = next(line for line in rendered.splitlines() if line.startswith("3. Review the lane blocker:"))
    assert "imports-validate" not in review_step
    assert "imports-preview" not in review_step
    assert "imports-apply" not in review_step
    assert "4. Prepare trusted rows only if the source review passes: data/staged/fundamentals/ or data/imports/fundamentals.csv" in rendered
    assert "6. Check rejected-row report: data/rejected/fundamentals_import_rejected.csv" in rendered
    assert "8. Rebuild lane proof: make readiness-snapshot PROFILE=default" in rendered
    assert "make reviewed-batch-compare PROFILE=default LANE=fundamentals" in rendered
    assert "Evidence expectation: Evidence required: before report, lane review output" not in rendered
    assert "Do not call META available until the rebuilt report proves the lane changed." not in rendered
    assert "9. If still blocked, keep the blocker visible and move to the next active/demo candidate: make trusted-data-pilot TICKERS=META TOP_N=1" in rendered
    assert "8. make stock-report-md" not in rendered
    assert "QQQ and SMH are excluded from this company pilot list" in rendered
    assert "Stop condition: if trusted source rows are unavailable" in rendered

    verbose = render_trusted_data_pilot_candidates(candidates, root=tmp_path, verbose=True)

    assert "Verbose candidate details:" in verbose
    assert "Need local proof detail?" not in verbose
    assert "1. META - Fundamentals / DCF proof path" in verbose
    assert "Rank reason: active-universe public-demo name; fundamentals / dcf proof path; priority 1; missing shares outstanding." in verbose
    assert "Next decision: Choose this company only if you can review trusted SEC or manual fundamentals rows" in verbose
    assert (
        "Decision gate: continue only if you have trusted SEC or manual fundamentals rows for the missing DCF fields"
        in verbose
    )
    assert "do not apply placeholder rows just to make the report look complete" in verbose
    assert "Packet command: make trusted-data-pilot-packet TICKER=META" in verbose
    assert "Lane check: make focus-fundamentals TICKER=META" in verbose
    assert "Review path: make sec-stage-queue TOP_N=25 -> make focus-fundamentals TICKER=META" in verbose
    assert "Local file status: fundamentals import 1 data row(s); staged fundamentals missing; rejected-row report present. File presence is not proof." in verbose
    assert "Rejected-row report to review: data/rejected/fundamentals_import_rejected.csv" in verbose
    assert "Evidence expectation: Evidence required: before report, lane review output" in verbose
    assert "Evidence row: META | before: run report | after: rerun report" in verbose
    assert "Do not call META available until the rebuilt report proves the lane changed." in verbose


def test_render_trusted_data_pilot_candidates_uses_peer_proof_for_peer_led_loop():
    candidates = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs at least 2 source-backed peer mappings",
                "focus_command": "make focus-peers TICKER=MU",
                "validation_sequence": "make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU -> make imports-validate -> make imports-preview -> make imports-apply",
            }
        ],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )

    rendered = render_trusted_data_pilot_candidates(candidates)

    assert "1. MU - Peer mapping proof path" not in rendered
    assert "peer_mapping" not in rendered
    assert "Packet command: make trusted-data-pilot-packet TICKER=MU" not in rendered
    assert "Lane check: make focus-peers TICKER=MU" not in rendered
    assert "3. Review the lane blocker: make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU" in rendered
    assert "Trusted row target: data/imports/peers.csv plus reviewed peer price/fundamentals rows when needed" not in rendered
    assert "Trusted input target: data/imports/peers.csv plus reviewed peer price/fundamentals rows when needed" in rendered
    assert "MU: Peer mapping proof path; missing input: needs at least 2 source-backed peer mappings; packet make trusted-data-pilot-packet TICKER=MU; skip if source proof is unavailable." in rendered
    assert "Rejected-row report to review: data/rejected/peers_import_rejected.csv" not in rendered
    assert (
        "Decision gate: continue only if you have source-backed peer relationships, not sector or industry similarity alone"
        not in rendered
    )
    assert "Decision gate: Decision gate:" not in rendered
    assert "leave peer valuation blocked and show peer context only when supported" not in rendered
    assert "8. Rebuild lane proof: make readiness-snapshot PROFILE=default" in rendered
    assert "make reviewed-batch-compare PROFILE=default LANE=peers" in rendered
    assert "sector or industry fallback" not in rendered.lower()

    verbose = render_trusted_data_pilot_candidates(candidates, verbose=True)

    assert "1. MU - Peer mapping proof path" in verbose
    assert "Packet command: make trusted-data-pilot-packet TICKER=MU" in verbose
    assert "Lane check: make focus-peers TICKER=MU" in verbose
    assert "Trusted row target: data/imports/peers.csv plus reviewed peer price/fundamentals rows when needed" in verbose
    assert "Rejected-row report to review: data/rejected/peers_import_rejected.csv" in verbose
    assert (
        "Decision gate: continue only if you have source-backed peer relationships, not sector or industry similarity alone"
        in verbose
    )
    assert "leave peer valuation blocked and show peer context only when supported" in verbose
    assert "sector or industry fallback" in verbose.lower()


def test_render_trusted_data_pilot_candidates_names_first_fundamentals_demo_when_peer_first():
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "peer_valuation_inputs",
                "missing_peer_reason": "peer fundamentals or peer price/market-cap context",
                "focus_command": "make focus-peers TICKER=MU",
                "validation_sequence": "make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU -> make focus-fundamentals TICKER=SNDK",
            }
        ],
        [
            {"ticker": "MU", "asset_type": "company", "in_active_universe": "True"},
            {"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"},
        ],
        top_n=10,
    )

    rendered = render_trusted_data_pilot_candidates(candidates).lower()

    assert "shortlist: mu, crdo." in rendered
    assert "start with one packet: make trusted-data-pilot-packet ticker=mu" in rendered
    assert "for a fundamentals/dcf proof demo, use make trusted-data-pilot-packet ticker=crdo" in rendered
    assert "review its lane: make peer-mapping-queue top_n=25 -> make focus-peers ticker=mu -> make focus-fundamentals ticker=sndk" in rendered
    assert "do not apply placeholder rows" in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_trusted_data_pilot_uses_peer_valuation_lane_for_mapped_dcf_ready_rows():
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "MU",
                "priority": "2",
                "dcf_ready": "True",
                "has_peer_mapping": "True",
                "peer_ready": "False",
                "missing_required_for_dcf": "",
                "missing_required_for_peer_relative": "peer fundamentals or peer price/market-cap context",
                "focus_command": "make focus-fundamentals TICKER=SNDK",
                "recommended_action": "Complete trusted peer fundamentals or peer price history before treating peer-relative context as ready.",
            }
        ],
        [],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.lane == "peer_valuation_inputs"
    assert candidate.next_command == "make focus-peers TICKER=MU"
    assert "make focus-fundamentals TICKER=SNDK" in candidate.validation_path
    assert "reviewed mapped-peer fundamentals" in pilot_trusted_row_path(candidate)
    assert "use data/imports/peers.csv only if mappings change" in pilot_trusted_row_path(candidate)
    assert "data/rejected/fundamentals_import_rejected.csv" in pilot_rejected_report_path(candidate)
    assert "data/rejected/price_import_rejected.csv" in pilot_rejected_report_path(candidate)

    rendered = render_trusted_data_pilot_candidates(candidates)

    assert "MU: Peer valuation inputs proof path" in rendered
    assert "missing input: peer fundamentals or peer price/market-cap context" in rendered
    assert "Review its lane: make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU -> make focus-fundamentals TICKER=SNDK" in rendered
    assert "Trusted input target: reviewed mapped-peer fundamentals in data/imports/fundamentals.csv or verified peer price history" in rendered
    assert "Peer mapping proof path" not in rendered


def test_render_trusted_data_pilot_candidates_uses_specific_peer_review_path_by_default():
    candidates = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs at least 2 source-backed peer mappings",
                "focus_command": "make focus-peers TICKER=MU",
            }
        ],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )

    rendered = render_trusted_data_pilot_candidates(candidates, verbose=True)

    assert "Review path: make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU" in rendered
    assert "3. Review the lane blocker: make peer-mapping-queue TOP_N=25 -> make focus-peers TICKER=MU" in rendered
    assert "make templates -> fill source-backed peers" not in rendered


def test_render_trusted_data_pilot_packet_prints_one_company_proof_loop(tmp_path):
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "revenue, fcf_margin",
                "focus_command": "make focus-fundamentals TICKER=CRDO",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )

    _write_text(tmp_path / "data" / "imports" / "fundamentals.csv", "ticker,revenue\nCRDO,1\n")
    _write_text(tmp_path / "data" / "rejected" / "fundamentals_import_rejected.csv", "source_file,source_row,ticker,rejection_reason\n")
    _write_text(tmp_path / "data" / "cache" / "sec" / "company_tickers.json", json.dumps({"0": {"cik_str": 1045810, "ticker": "CRDO", "title": "CREDO TECHNOLOGY GROUP HOLDING LTD"}}))
    _write_sec_submission_cache(tmp_path)
    _write_sec_filing_document_cache(tmp_path)

    rendered = render_trusted_data_pilot_packet(candidates[0], requested_ticker="CRDO", root=tmp_path)

    assert "Trusted Data Pilot Evidence Packet" in rendered
    assert "Read-only: this command prints a one-company proof loop" in rendered
    assert "Ticker: CRDO" in rendered
    assert "Pilot lane: Fundamentals / DCF proof path" in rendered
    assert "fundamentals_dcf" not in rendered
    assert "Rank reason: active-universe public-demo name; fundamentals / dcf proof path; priority 1; missing revenue, free-cash-flow margin." in rendered
    assert "Primary lane input: revenue, free-cash-flow margin" in rendered
    assert "Secondary locked context:" not in rendered
    assert "fcf_margin" not in rendered
    assert "Next decision: Choose this company only if you can review trusted SEC or manual fundamentals rows" in rendered
    assert (
        "Decision gate: continue only if you have trusted SEC or manual fundamentals rows for the missing DCF fields"
        in rendered
    )
    assert "If not, leave fundamentals and DCF blocked" in rendered
    assert "do not apply placeholder rows just to make the report look complete" in rendered
    assert "Trusted row target: data/staged/fundamentals/ or data/imports/fundamentals.csv" in rendered
    assert "Local file status: fundamentals import 1 data row(s); staged fundamentals missing; rejected-row report present. File presence is not proof." in rendered
    assert "SEC submissions metadata packet:" in rendered
    assert "Source usage: metadata_evidence_only" in rendered
    assert "Ticker/entity validation: CRDO matched SEC submissions tickers for CREDO TECHNOLOGY GROUP HOLDING LTD" in rendered
    assert "SIC/industry: 3674 - Semiconductors and Related Devices" in rendered
    assert "Latest filing: 10-K filed 2026-06-16 accession 0000950170-26-000123" in rendered
    assert "Boundary: SEC submissions metadata supports ticker/entity/SIC/filing-recency evidence only" in rendered
    assert "does not unlock fundamentals, share count, DCF, valuation, earnings, or analyst estimates" in rendered
    assert "Tiered coverage snapshot:" in rendered
    assert "metadata_ready: available for identity, SIC/industry, exchange, and filing recency only" in rendered
    assert "share_count_ready: not ready until a reviewed import uses source-backed shares_outstanding" in rendered
    assert "peer_candidate_context: contextual only; trusted_peer_ready requires reviewed peer rows" in rendered
    assert "optional_context_locked: earnings and estimates remain locked until trusted optional rows exist" in rendered
    assert "SEC filing document share-count fallback:" in rendered
    assert "Source usage: share_count_evidence_only" in rendered
    assert "Explicit share-count fact: dei:EntityCommonStockSharesOutstanding = 245,000,000" in rendered
    assert "Filing document: 10-K filed 2026-06-16 accession 0000950170-26-000123 document crdo-20260429.htm" in rendered
    assert "does not unlock DCF unless it is validated, previewed, applied, and rebuilt into readiness" in rendered
    assert "One-company evidence packet:" in rendered
    assert "What this proves before any conclusion changes:" in rendered
    assert "Baseline: snapshot current readiness and generate a before report so the starting mode is visible." in rendered
    assert "Source proof: review CRDO in the Fundamentals / DCF proof path and add rows only when the source evidence is trusted." in rendered
    assert "Validation: validate, preview, and check rejected rows before applying any local CSV change." in rendered
    assert "Rebuild: rerun readiness and the stock report; only the rebuilt report can prove the lane changed." in rendered
    assert "How to read the outcome:" in rendered
    assert "Supported: CRDO moves forward only if rebuilt readiness and the regenerated report show the lane is ready." in rendered
    assert "Still blocked: keep revenue, free-cash-flow margin visible when validation fails, rejected rows appear, or the report remains locked." in rendered
    assert "Skip: if source proof is unavailable, do not apply placeholder rows; move to the next shortlisted company." in rendered
    assert "Outcome states: supported means rebuilt readiness and the regenerated report prove the lane changed" in rendered
    assert "still_blocked means validation failed" in rendered
    assert "skipped means source proof was unavailable for CRDO" in rendered
    assert "1. Baseline readiness: make readiness-snapshot PROFILE=default" in rendered
    assert "2. Before report: make stock-report-md TICKER=CRDO" in rendered
    assert "3. Focused blocker check: make focus-fundamentals TICKER=CRDO" in rendered
    assert "4. Prepare or stage trusted rows only if source review passes: data/staged/fundamentals/ or data/imports/fundamentals.csv" in rendered
    assert "5. Validate and preview first: make imports-validate IMPORT_TICKERS=CRDO && make imports-preview IMPORT_TICKERS=CRDO" in rendered
    assert "6. Check rejected-row report: data/rejected/fundamentals_import_rejected.csv" in rendered
    assert "7. Apply only if the gate passes: make imports-apply IMPORT_TICKERS=CRDO" in rendered
    assert "make readiness-snapshot PROFILE=default" in rendered
    assert "make reviewed-batch-compare PROFILE=default LANE=fundamentals" in rendered
    assert "8. Rebuild proof and after report:" in rendered
    assert "8. After report:" not in rendered
    assert "9. Record the evidence row and keep any remaining blocker visible." in rendered
    assert "Evidence required: before report, lane review output, trusted source row or source note" in rendered
    assert "Do not call CRDO available until the rebuilt report proves the lane changed." in rendered
    assert "Evidence table row to record:" in rendered
    assert "ticker | before_mode | after_mode | outcome_state | changed_inputs | validation_commands | report_path | still_blocked_reason" in rendered
    assert (
        "CRDO | before: run report | after: rerun report | "
        "outcome_state: supported/candidate_context_only/still_blocked/skipped/excluded | revenue, free-cash-flow margin"
        in rendered
    )
    assert "outputs/stock_reports/crdo.md" in rendered
    assert "keep visible if source proof is unavailable or readiness remains blocked" in rendered
    assert "still_blocked_reason" in rendered
    assert "Stop condition: if trusted source rows are unavailable" in rendered


def test_render_trusted_data_pilot_packet_separates_primary_lane_from_optional_context(tmp_path):
    candidates = build_trusted_data_pilot_candidates(
        [],
        [],
        [
            {
                "ticker": "MU",
                "asset_type": "company",
                "in_active_universe": "True",
                "peer_ready": "False",
                "missing_data": "peers: needs at least 2 peers with momentum-ready price history; earnings: trusted local CSV input; analyst_estimates: trusted local CSV input",
                "next_action": "make focus-peers TICKER=MU",
            }
        ],
        top_n=10,
    )
    _write_text(tmp_path / "data" / "imports" / "peers.csv", "ticker,peer_ticker,source\nMU,NVDA,source note\n")

    rendered = render_trusted_data_pilot_packet(candidates[0], requested_ticker="MU", root=tmp_path)

    assert "Primary lane input: peers: needs at least 2 peers with momentum-ready price history" in rendered
    assert "Secondary locked context: earnings: trusted local CSV input; analyst estimates: trusted local CSV input" in rendered
    assert "Rank reason: active-universe public-demo name; peer mapping proof path; priority 2; missing peers: needs at least 2 peers with momentum-ready price history." in rendered
    assert (
        "MU | before: run report | after: rerun report | outcome_state: supported/candidate_context_only/still_blocked/skipped/excluded | "
        "peers: needs at least 2 peers with momentum-ready price history |"
        in rendered
    )
    assert "analyst_estimates" not in rendered
    assert "buy" not in rendered.lower()
    assert "sell" not in rendered.lower()


def test_render_trusted_data_pilot_packet_handles_non_candidate_without_inventing_data():
    rendered = render_trusted_data_pilot_packet(None, requested_ticker="QQQ")

    assert "No operating-company pilot candidate matched QQQ." in rendered
    assert "Run `make project-status` first" in rendered
    assert "make provider-setup-checklist" in rendered
    assert "QQQ and SMH are not operating-company DCF pilot targets" in rendered


def test_load_trusted_data_pilot_candidates_prefers_session_executable_paths(tmp_path):
    _write_text(
        tmp_path / "outputs" / "fundamentals_peer_worklist.csv",
        "ticker,priority,dcf_ready,missing_required_for_dcf,focus_command\n"
        "META,1,False,shares_outstanding,make focus-fundamentals TICKER=META\n",
    )
    _write_text(
        tmp_path / "outputs" / "peer_unlock_worklist.csv",
        "ticker,priority,peer_blocker_type,missing_peer_reason,focus_command\n"
        "MU,2,missing_peer_mapping,needs source-backed peer mappings,make focus-peers TICKER=MU\n",
    )
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,peer_ready\n"
        "META,company,True,False\n"
        "MU,company,True,False\n",
    )
    _write_text(
        tmp_path / "outputs" / "session_source_preflight.json",
        json.dumps(
            {
                "session_flags": ["session_sec_unavailable", "session_yfinance_unavailable"],
                "preferred_lane_order": ["peer_mapping_proof", "local_reviewed_fundamentals_share_count"],
                "sources": {
                    "sec": {"status": "unavailable", "detail": "dns failed"},
                    "yfinance_stage": {"status": "unavailable", "detail": "host resolution failed"},
                    "local_fundamentals": {"status": "missing_file", "detail": "Canonical local fundamentals file is not present."},
                },
            },
            indent=2,
        ),
    )

    candidates = load_trusted_data_pilot_candidates(root=tmp_path, top_n=10)

    assert [candidate.ticker for candidate in candidates[:2]] == ["MU", "META"]


def test_load_trusted_data_pilot_candidates_skips_reviewed_non_actionable_fundamentals(tmp_path):
    _write_text(
        tmp_path / "outputs" / "fundamentals_peer_worklist.csv",
        "ticker,priority,dcf_ready,missing_required_for_dcf,focus_command\n"
        "AARD,1,False,\"revenue, fcf_margin\",make focus-fundamentals TICKER=AARD\n"
        "ABOS,2,False,\"revenue, fcf_margin\",make focus-fundamentals TICKER=ABOS\n",
    )
    _write_text(tmp_path / "outputs" / "peer_unlock_worklist.csv", "ticker,priority,peer_blocker_type,missing_peer_reason,focus_command\n")
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,dcf_ready\n"
        "AARD,company,False,False\n"
        "ABOS,company,False,False\n",
    )
    _write_text(
        tmp_path / "data" / "reviewed_batch_proofs.csv",
        "batch_id,review_date,reviewer,lane,scope,tickers,command_run,validation_result,preview_result,apply_result,"
        "pre_run_readiness_snapshot,post_run_readiness_snapshot,changed_readiness_counts,changed_tickers,source_files,"
        "generated_artifacts_reviewed,final_outcome,notes\n"
        "RB-AARD,2026-06-30,local reviewer,fundamentals_dcf,one ticker,AARD,cmd,valid,preview,not_applied,"
        "before,after,none,none,data/imports/fundamentals.csv,excluded,skipped,source row did not prove missing fields\n",
    )

    candidates = load_trusted_data_pilot_candidates(root=tmp_path, top_n=10)

    assert [candidate.ticker for candidate in candidates] == ["ABOS"]


def test_load_trusted_data_pilot_candidates_refills_after_reviewed_filter(tmp_path):
    _write_text(
        tmp_path / "outputs" / "fundamentals_peer_worklist.csv",
        "ticker,priority,dcf_ready,missing_required_for_dcf,focus_command\n"
        "AARD,1,False,\"revenue, fcf_margin\",make focus-fundamentals TICKER=AARD\n"
        "ABOS,2,False,\"revenue, fcf_margin\",make focus-fundamentals TICKER=ABOS\n",
    )
    _write_text(tmp_path / "outputs" / "peer_unlock_worklist.csv", "ticker,priority,peer_blocker_type,missing_peer_reason,focus_command\n")
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,dcf_ready\n"
        "AARD,company,False,False\n"
        "ABOS,company,False,False\n",
    )
    _write_text(
        tmp_path / "data" / "reviewed_batch_proofs.csv",
        "batch_id,review_date,reviewer,lane,scope,tickers,command_run,validation_result,preview_result,apply_result,"
        "pre_run_readiness_snapshot,post_run_readiness_snapshot,changed_readiness_counts,changed_tickers,source_files,"
        "generated_artifacts_reviewed,final_outcome,notes\n"
        "RB-AARD,2026-06-30,local reviewer,fundamentals_dcf,one ticker,AARD,cmd,valid,preview,not_applied,"
        "before,after,none,none,data/imports/fundamentals.csv,excluded,skipped,source row did not prove missing fields\n",
    )

    candidates = load_trusted_data_pilot_candidates(root=tmp_path, top_n=1)

    assert [candidate.ticker for candidate in candidates] == ["ABOS"]


def test_render_trusted_data_pilot_candidates_explains_exhausted_reviewed_blockers(tmp_path):
    _write_text(
        tmp_path / "data" / "reviewed_batch_proofs.csv",
        "batch_id,review_date,reviewer,lane,scope,tickers,command_run,validation_result,preview_result,apply_result,"
        "pre_run_readiness_snapshot,post_run_readiness_snapshot,changed_readiness_counts,changed_tickers,source_files,"
        "generated_artifacts_reviewed,final_outcome,notes\n"
        "RB-AEC,2026-07-01,local reviewer,fundamentals,reviewed ticker scope,AEC,cmd,valid,preview,not_applied,"
        "before,after,none,none,data/imports/fundamentals.csv,excluded,still_blocked,missing source-backed fundamentals bundle\n",
    )

    rendered = render_trusted_data_pilot_candidates([], root=tmp_path).lower()

    assert "no operating-company pilot candidates matched the current filters" in rendered
    assert "reviewed non-actionable fundamentals/share-count outcome" in rendered
    assert "new provider data, keyed sources, reviewed manual source rows, or changed blockers" in rendered
    assert "make dcf-input-proof-queue top_n=10" in rendered
    assert "next source setup check: make session-source-preflight" in rendered
    assert "try: make trusted-data-pilot-candidates" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_render_trusted_data_pilot_candidates_uses_local_review_path_when_sec_unavailable(tmp_path):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [],
        [{"ticker": "META", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]
    _write_text(tmp_path / "data" / "fundamentals.csv", "ticker,source\nMETA,manual\n")
    _write_text(
        tmp_path / "outputs" / "session_source_preflight.json",
        json.dumps(
            {
                "session_flags": ["session_sec_unavailable", "session_yfinance_unavailable"],
                "preferred_lane_order": ["local_reviewed_fundamentals_share_count"],
                "sources": {
                    "sec": {"status": "unavailable", "detail": "dns failed"},
                    "yfinance_stage": {"status": "unavailable", "detail": "host resolution failed"},
                    "local_fundamentals": {"status": "available", "detail": "Found 1 local fundamentals row."},
                },
            },
            indent=2,
        ),
    )

    rendered = render_trusted_data_pilot_candidates([candidate], root=tmp_path)

    assert "Review its lane: make dcf-input-proof-queue TOP_N=25 -> make focus-fundamentals TICKER=META" in rendered
    assert "3. Review the lane blocker: make dcf-input-proof-queue TOP_N=25 -> make focus-fundamentals TICKER=META" in rendered
    assert "make sec-stage-queue" not in rendered


def test_render_trusted_data_pilot_packet_surfaces_session_boundary_for_blocked_fundamentals(tmp_path):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [],
        [{"ticker": "META", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]
    _write_text(
        tmp_path / "outputs" / "session_source_preflight.json",
        json.dumps(
            {
                "session_flags": ["session_sec_unavailable", "session_yfinance_unavailable"],
                "preferred_lane_order": ["peer_mapping_proof", "local_reviewed_fundamentals_share_count"],
                "sources": {
                    "sec": {"status": "unavailable", "detail": "dns failed"},
                    "yfinance_stage": {"status": "unavailable", "detail": "host resolution failed"},
                    "local_fundamentals": {"status": "missing_file", "detail": "Canonical local fundamentals file is not present."},
                },
            },
            indent=2,
        ),
    )

    rendered = render_trusted_data_pilot_packet(candidate, requested_ticker="META", root=tmp_path)

    assert "Session source availability:" in rendered
    assert "session_sec_unavailable, session_yfinance_unavailable" in rendered
    assert "Session boundary: SEC and Yahoo-backed fundamentals are unavailable in this session" in rendered


def test_trusted_data_pilot_packet_uses_local_sec_cik_when_ticker_map_cache_is_missing(tmp_path):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "HOOD",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=HOOD",
            }
        ],
        [],
        [{"ticker": "HOOD", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )[0]
    _write_text(
        tmp_path / "data" / "fundamentals.csv",
        "ticker,sec_cik,sec_entity_name\nHOOD,1783879,\"Robinhood Markets, Inc.\"\n",
    )

    rendered = render_trusted_data_pilot_packet(candidate, requested_ticker="HOOD", root=tmp_path)

    assert "SEC submissions metadata packet:" in rendered
    assert "Status: unavailable (cached_submission_missing)" in rendered
    assert "HOOD CIK 0001783879" in rendered
    assert "SEC filing document share-count fallback:" in rendered
    assert "Status: unavailable (cached_submission_missing)" in rendered
    assert "ticker_not_found_in_sec_ticker_map" not in rendered
    assert "metadata supports ticker/entity/SIC/filing-recency evidence only" in rendered
    assert "does not unlock fundamentals, share count, DCF, valuation, earnings, or analyst estimates" in rendered


def test_render_trusted_data_pilot_board_summarizes_batch_without_writing_files(tmp_path):
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs at least 2 source-backed peer mappings",
                "focus_command": "make focus-peers TICKER=MU",
            }
        ],
        [
            {"ticker": "META", "asset_type": "company", "in_active_universe": "True"},
            {"ticker": "MU", "asset_type": "company", "in_active_universe": "True"},
        ],
        top_n=10,
    )
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready\n"
        "META,company,True,True,True,False,False,False\n"
        "MU,company,True,True,True,True,True,False\n",
    )

    rendered = render_trusted_data_pilot_board(candidates, root=tmp_path)

    assert "Trusted Data Pilot Board" in rendered
    assert "without refreshing, importing, applying rows, writing CSVs" in rendered
    assert "Tickers reviewed: MU,META" in rendered
    assert "Outcome mix: still_blocked: 2" in rendered
    assert "Fundamentals / DCF proof path: 1" in rendered
    assert "Peer mapping proof path: 1" in rendered
    assert "Lane-group workflows:" in rendered
    assert "- Fundamentals / DCF proof path:" in rendered
    assert "candidate_count: 1" in rendered
    assert "tickers: META" in rendered
    assert "shared_blocker_theme: shares outstanding" in rendered
    assert "shared_review_command_pattern: make focus-fundamentals TICKER=META" in rendered
    assert "trusted_row_target: data/staged/fundamentals/ or data/imports/fundamentals.csv" in rendered
    assert "rejected_row_report: data/rejected/fundamentals_import_rejected.csv" in rendered
    assert "proof_command_pattern: make readiness-snapshot PROFILE=default" in rendered
    assert "make reviewed-batch-compare PROFILE=default LANE=fundamentals" in rendered
    assert "stop_condition: stop if source proof is unavailable" in rendered
    assert "batch_status: review_only" in rendered
    assert "- Peer mapping proof path:" in rendered
    assert "tickers: MU" in rendered
    assert "trusted_row_target: data/imports/peers.csv plus reviewed peer price/fundamentals rows when needed" in rendered
    assert "rejected_row_report: data/rejected/peers_import_rejected.csv" in rendered
    assert "Batch board:" in rendered
    assert "MU: still_blocked; Peer mapping proof path" in rendered
    assert "META: still_blocked; Fundamentals / DCF proof path" in rendered
    assert "Batch decision rule:" in rendered
    assert "Apply no rows from this board" in rendered
    assert "Suggested batch next step:" in rendered
    assert "Start with lane group: Peer mapping proof path" in rendered
    assert "Lane tickers: MU" in rendered
    assert "Review command pattern: make focus-peers TICKER=MU" in rendered
    assert "First review command:" not in rendered
    assert "make trusted-data-pilot-evidence TICKERS=MU,META" in rendered
    assert not (tmp_path / "outputs" / "trusted_data_pilot_evidence.csv").exists()
    assert "buy" not in rendered.lower()
    assert "sell" not in rendered.lower()
    assert "recommend" not in rendered.lower()


def test_render_trusted_data_pilot_board_empty_state_avoids_candidate_retry_loop(tmp_path):
    rendered = render_trusted_data_pilot_board([], root=tmp_path).lower()

    assert "no operating-company pilot candidates matched the current filters" in rendered
    assert "next source setup check: make session-source-preflight" in rendered
    assert "next command: make trusted-data-pilot-candidates" not in rendered


def test_render_trusted_data_pilot_lane_prints_ordered_evidence_summary_without_writing_files(tmp_path):
    candidates = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "META",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
                "focus_command": "make focus-fundamentals TICKER=META",
            }
        ],
        [],
        [{"ticker": "META", "asset_type": "company", "in_active_universe": "True"}],
        top_n=10,
    )

    rendered = render_trusted_data_pilot_lane("dcf", candidates, root=tmp_path)

    assert "Trusted Data Pilot Lane Runbook" in rendered
    assert "Read-only: this command prints lane-specific steps" in rendered
    assert "Lane: Fundamentals / DCF proof path" in rendered
    assert "Batch status: review_only" in rendered
    assert "Candidate count in selected scope: 1" in rendered
    assert "Candidate tickers: META" in rendered
    assert "Current blocker theme: shares outstanding" in rendered
    assert "Next safe command: make trusted-data-pilot-lane LANE=fundamentals_dcf" in rendered
    assert "Ordered lane steps:" in rendered
    assert "1. Run make trusted-data-pilot-candidates TOP_N=10" in rendered
    assert "Lane evidence summary:" in rendered
    assert "What proves the lane: Rebuilt readiness shows fundamentals_ready and dcf_ready" in rendered
    assert "Rows/files needed: SEC-staged or reviewed manual rows" in rendered
    assert "Rejected-row reports that matter: data/rejected/fundamentals_import_rejected.csv" in rendered
    assert "Command that confirms readiness changed: make readiness-snapshot PROFILE=default" in rendered
    assert "make reviewed-batch-compare PROFILE=default LANE=fundamentals" in rendered
    assert "What remains blocked: trusted revenue" in rendered
    assert "Outcome contract:" in rendered
    assert "supported: rebuilt readiness and regenerated reports prove the lane changed" in rendered
    assert "still_blocked: source proof is missing" in rendered
    assert "Current lane candidates:" in rendered
    assert "META: missing shares outstanding; review make focus-fundamentals TICKER=META" in rendered
    assert "Guardrail: do not fabricate prices, fundamentals, peers, earnings, analyst estimates" in rendered
    assert not (tmp_path / "outputs" / "trusted_data_pilot_evidence.csv").exists()
    assert "buy" not in rendered.lower()
    assert "sell" not in rendered.lower()


def test_pilot_lane_summary_rows_include_locked_and_price_lanes():
    candidates = build_trusted_data_pilot_candidates([], [], [], top_n=10)

    rows = pilot_lane_summary_rows(candidates)
    by_lane = {row["lane"]: row for row in rows}

    assert by_lane["optional_context_locked"]["status"] == "locked"
    assert "earnings and analyst estimates remain locked" in by_lane["optional_context_locked"]["blocker_theme"]
    assert by_lane["price_coverage"]["status"] == "safe_to_batch_dry_run"
    assert by_lane["price_coverage"]["next_safe_command"] == "make price-refresh-loop DRY_RUN=1 MAX_CANDIDATES=3500 TOP_N=100 PROVIDER=auto"


def test_load_trusted_data_pilot_candidates_uses_selected_local_profile(tmp_path, monkeypatch):
    _write_text(
        tmp_path / "outputs" / "peer_unlock_worklist.csv",
        "ticker,priority,peer_blocker_type,missing_peer_reason,focus_command\n"
        "MU,2,missing_peer_mapping,needs source-backed peer mappings,make focus-peers TICKER=MU\n",
    )
    _write_text(
        tmp_path / "outputs" / "fundamentals_peer_worklist.csv",
        "ticker,priority,dcf_ready,missing_required_for_dcf,focus_command\n",
    )
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,peer_ready\nMU,company,True,False\n",
    )
    _write_text(
        tmp_path / "outputs" / "local" / "peer_unlock_worklist.csv",
        "ticker,priority,peer_blocker_type,missing_peer_reason,focus_command\n",
    )
    _write_text(
        tmp_path / "outputs" / "local" / "fundamentals_peer_worklist.csv",
        "ticker,priority,dcf_ready,missing_required_for_dcf,focus_command\n",
    )
    _write_text(
        tmp_path / "data" / "local" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,peer_ready\nMU,company,True,True\n",
    )
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")

    candidates = load_trusted_data_pilot_candidates(root=tmp_path, top_n=10)

    assert "MU" not in {candidate.ticker for candidate in candidates}


def test_trusted_data_pilot_cli_prints_selected_profile_paths(tmp_path, monkeypatch, capsys):
    _write_text(
        tmp_path / "outputs" / "local" / "peer_unlock_worklist.csv",
        "ticker,priority,peer_blocker_type,missing_peer_reason,focus_command\n",
    )
    _write_text(
        tmp_path / "outputs" / "local" / "fundamentals_peer_worklist.csv",
        "ticker,priority,dcf_ready,missing_required_for_dcf,focus_command\n",
    )
    _write_text(
        tmp_path / "data" / "local" / "reports" / "ticker_readiness_report.csv",
        "ticker,asset_type,in_active_universe,peer_ready\nMU,company,True,True\n",
    )
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["trusted_data_pilot", "--top-n", "10"])

    trusted_data_pilot_main()

    rendered = capsys.readouterr().out
    assert f"Project root: {tmp_path}" in rendered
    assert f"Data dir: {tmp_path / 'data' / 'local'}" in rendered
    assert f"Outputs dir: {tmp_path / 'outputs' / 'local'}" in rendered
    assert "Profile: Local Research (local)" in rendered
    assert "Saved readiness coverage: price=unavailable; fundamentals=unavailable; DCF=unavailable; peers=1/1" in rendered


def test_pilot_local_file_status_does_not_mix_default_imports_into_local_profile(tmp_path, monkeypatch):
    candidate = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_mapping",
                "missing_peer_reason": "needs source-backed peer mappings",
            }
        ],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
        top_n=1,
    )[0]
    _write_text(tmp_path / "data" / "imports" / "peers.csv", "ticker,peer_ticker\nMU,WDC\n")
    _write_text(
        tmp_path / "data" / "local" / "imports" / "peers.csv",
        "ticker,peer_ticker\nMU,SNDK\nMU,000660.KS\n",
    )
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")

    status = pilot_local_file_status(candidate, root=tmp_path)

    assert "peer import 2 data row(s)" in status
    assert "peer import 1 data row(s)" not in status


def test_evidence_rows_use_selected_profile_readiness_and_report(tmp_path, monkeypatch):
    candidate = build_trusted_data_pilot_candidates(
        [],
        [
            {
                "ticker": "MU",
                "priority": "2",
                "peer_blocker_type": "missing_peer_valuation_inputs",
                "missing_peer_reason": "needs peer valuation inputs",
            }
        ],
        [{"ticker": "MU", "asset_type": "company", "in_active_universe": "True"}],
        top_n=1,
    )[0]
    readiness_header = "ticker,asset_type,dcf_ready,peer_ready,missing_data\n"
    _write_text(
        tmp_path / "data" / "reports" / "ticker_readiness_report.csv",
        readiness_header + "MU,company,True,False,peers blocked\n",
    )
    _write_text(
        tmp_path / "data" / "local" / "reports" / "ticker_readiness_report.previous.csv",
        readiness_header + "MU,company,True,False,peers blocked\n",
    )
    _write_text(
        tmp_path / "data" / "local" / "reports" / "ticker_readiness_report.csv",
        readiness_header + "MU,company,True,True,\n",
    )
    _write_text(
        tmp_path / "data" / "local" / "reports" / "peer_readiness_report.csv",
        "ticker,peer_valuation_ready,sample_peers,"
        "peer_count,peer_valuation_ready_count,peer_valuation_anchor_eligible_count,peer_valuation_anchor_blockers\n"
        "MU,True,SNDK|000660.KS,2,2,2,\n",
    )
    _write_text(
        tmp_path / "outputs" / "local" / "stock_reports" / "mu.md",
        "# MU\n\n- Mode: DCF-ready review.\n",
    )
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")

    rows = build_trusted_data_pilot_evidence_rows([candidate], root=tmp_path)

    assert rows[0]["outcome_state"] == "supported"
    assert rows[0]["after_mode"] == "DCF-ready review"


def test_packet_does_not_fall_back_to_default_sec_cache_for_local_profile(tmp_path, monkeypatch):
    candidate = build_trusted_data_pilot_candidates(
        [
            {
                "ticker": "CRDO",
                "priority": "1",
                "dcf_ready": "False",
                "missing_required_for_dcf": "shares_outstanding",
            }
        ],
        [],
        [{"ticker": "CRDO", "asset_type": "company", "in_active_universe": "True"}],
        top_n=1,
    )[0]
    _write_sec_submission_cache(tmp_path)
    _write_text(
        tmp_path / "data" / "local" / "fundamentals.csv",
        "ticker,sec_cik,sec_entity_name\nCRDO,1045810,CREDO TECHNOLOGY GROUP HOLDING LTD\n",
    )
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")

    rendered = render_trusted_data_pilot_packet(candidate, requested_ticker="CRDO", root=tmp_path)

    assert "SEC submissions metadata packet:" in rendered
    assert "Status: unavailable (cached_submission_missing)" in rendered
    assert "0000950170-26-000123" not in rendered
