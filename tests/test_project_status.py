import json
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest

import src.project_status as project_status
from src.continuation_gate import ContinuationGate
from src.profile_context import CoverageCounts
from src.project_status import build_project_status_payload, main, write_project_status_output


def _write_minimal_local_data(root: Path) -> None:
    data_dir = root / "data"
    outputs_dir = root / "outputs"
    data_dir.mkdir()
    outputs_dir.mkdir()
    (root / "config.yaml").write_text(Path("config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    pd.DataFrame(
        [
            {"ticker": "NVDA", "date": "2026-01-01", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1000},
            {"ticker": "NVDA", "date": "2026-01-02", "open": 10, "high": 12, "low": 9, "close": 11, "volume": 1100},
        ]
    ).to_csv(data_dir / "prices.csv", index=False)
    pd.DataFrame([{"ticker": "NVDA", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"}]).to_csv(
        data_dir / "universe.csv",
        index=False,
    )
    pd.DataFrame([{"ticker": "NVDA", "shares": 1, "primarypurpose": "Momentum Leader"}]).to_csv(
        data_dir / "holdings.csv",
        index=False,
    )
    pd.DataFrame([{"ticker": "NVDA", "theme": "AI"}]).to_csv(data_dir / "fundamentals.csv", index=False)


def _write_fast_status_artifacts(root: Path) -> None:
    data_dir = root / "data"
    reports_dir = data_dir / "reports"
    outputs_dir = root / "outputs"
    reports_dir.mkdir(parents=True, exist_ok=True)
    outputs_dir.mkdir(parents=True, exist_ok=True)
    (root / "config.yaml").write_text(Path("config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    pd.DataFrame(
        [
            {
                "ticker": "NVDA",
                "price_ready": True,
                "momentum_ready": True,
                "fundamentals_ready": True,
                "dcf_ready": True,
                "peer_ready": False,
            },
            {
                "ticker": "AMD",
                "price_ready": False,
                "momentum_ready": False,
                "fundamentals_ready": False,
                "dcf_ready": False,
                "peer_ready": False,
            },
        ]
    ).to_csv(reports_dir / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {"dataset": "prices", "availability_status": "available", "is_required": True, "is_optional": False, "focus_command": "make status"},
            {"dataset": "fundamentals", "availability_status": "partial", "is_required": False, "is_optional": True, "focus_command": "make imports-validate"},
            {"dataset": "earnings", "availability_status": "manual_only", "is_required": False, "is_optional": True, "focus_command": "make templates"},
        ]
    ).to_csv(outputs_dir / "data_source_status.csv", index=False)
    pd.DataFrame(
        [
            {
                "dataset": "fundamentals",
                "ticker": "AMD",
                "status": "partial",
                "recommended_action": "Run make focus-fundamentals TICKER=AMD.",
            }
        ]
    ).to_csv(outputs_dir / "data_gap_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "priority": 1,
                "ticker": "AMD",
                "dataset": "fundamentals",
                "status": "missing",
                "reason": "Missing trusted fundamentals.",
                "recommended_action": "Run make focus-fundamentals TICKER=AMD.",
                "focus_command": "make focus-fundamentals TICKER=AMD",
                "example_command": "make sec-stage TICKERS=AMD",
            }
        ]
    ).to_csv(outputs_dir / "data_onboarding_actions.csv", index=False)
    pd.DataFrame(
        [
            {
                "bundle_name": "SEC Fundamentals Bundle",
                "lane": "fundamentals",
                "scope": "broader_queue",
                "ticker_count": 1,
                "tickers": "AMD",
                "runbook_shortcut_command": "make runbook-fundamentals-broader",
                "goal_summary": "Advance trusted fundamentals.",
            }
        ]
    ).to_csv(outputs_dir / "command_bundles.csv", index=False)
    pd.DataFrame(
        [
            {"Step": "Fix top fundamentals blocker", "Command": "make focus-fundamentals TICKER=AMD", "Reason": "Missing trusted fundamentals."}
        ]
    ).to_csv(outputs_dir / "project_status_next_steps.csv", index=False)


def test_project_status_payload_is_read_only_and_summarizes_local_gaps(tmp_path: Path):
    _write_minimal_local_data(tmp_path)

    payload = build_project_status_payload(tmp_path, top_n=3)

    assert payload["summary"]["data_sources_total"] >= 1
    assert payload["summary"]["tickers_total"] == 1
    assert payload["summary"]["tickers_with_prices"] == 1
    assert len(payload["top_onboarding_actions"]) <= 3
    assert payload["top_onboarding_actions"][0]["focus_command"] == "make focus-price TICKER=NVDA"
    assert payload["top_onboarding_actions"][0]["example_command"] == "make price-normalize INPUT=data/raw/prices/NVDA.csv TICKER=NVDA SOURCE=yahoo_manual"
    assert payload["recommended_next_command_rows"][0]["Command"] == "make focus-price TICKER=NVDA"
    assert "make runbook-prices" in payload["recommended_next_commands"]
    assert "make verify" in payload["recommended_next_commands"]
    assert not (tmp_path / "outputs" / "project_status.json").exists()


def test_project_status_prefers_central_readiness_dcf_count(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    reports_dir = tmp_path / "data" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "fundamentals_ready": True, "dcf_ready": False},
            {"ticker": "AMD", "fundamentals_ready": True, "dcf_ready": True},
        ]
    ).to_csv(reports_dir / "ticker_readiness_report.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=3)

    assert payload["summary"]["tickers_fundamentals_ready"] == 2
    assert payload["summary"]["tickers_dcf_ready"] == 1
    assert payload["coverage_populations"]["working_universe"]["total"] == 1
    assert payload["coverage_populations"]["saved_readiness"] == {
        "status": "available",
        "total": 2,
        "price_ready": None,
        "momentum_ready": None,
        "fundamentals_ready": 2,
        "dcf_ready": 1,
        "peer_ready": None,
        "source": "data/reports/ticker_readiness_report.csv",
        "profile_key": "default",
        "data_dir": str(tmp_path / "data"),
    }
    assert payload["summary_count_origins"]["tickers_fundamentals_ready"] == "saved_readiness"
    assert "fundamentals 2/1" not in str(payload["remaining_public_stage_rows"])
    assert "DCF 1/1" not in str(payload["remaining_public_stage_rows"])


def test_project_status_saved_summary_uses_same_valid_rows_as_explicit_population(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    reports_dir = tmp_path / "data" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([
        {"ticker": "NVDA", "fundamentals_ready": True, "dcf_ready": True},
        {"ticker": "", "fundamentals_ready": True, "dcf_ready": True},
    ]).to_csv(reports_dir / "ticker_readiness_report.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=2)

    assert payload["coverage_populations"]["saved_readiness"]["total"] == 1
    assert payload["summary"]["tickers_fundamentals_ready"] == 1
    assert payload["summary"]["tickers_dcf_ready"] == 1


def test_project_status_payload_respects_ticker_slice_for_read_only_views(tmp_path: Path):
    data_dir = tmp_path / "data"
    outputs_dir = tmp_path / "outputs"
    data_dir.mkdir()
    outputs_dir.mkdir()
    (tmp_path / "config.yaml").write_text(Path("config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    pd.DataFrame(
        [
            {"ticker": "NVDA", "date": "2026-01-01", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1000},
            {"ticker": "NVDA", "date": "2026-01-02", "open": 10, "high": 12, "low": 9, "close": 11, "volume": 1100},
        ]
    ).to_csv(data_dir / "prices.csv", index=False)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"},
            {"ticker": "AMD", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"},
        ]
    ).to_csv(data_dir / "universe.csv", index=False)
    pd.DataFrame([{"ticker": "NVDA", "shares": 1, "primarypurpose": "Momentum Leader"}]).to_csv(
        data_dir / "holdings.csv",
        index=False,
    )
    pd.DataFrame([{"ticker": "NVDA", "theme": "AI"}]).to_csv(data_dir / "fundamentals.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=5, tickers=["nvda"])

    assert payload["summary"]["tickers_total"] == 1
    assert payload["summary"]["onboarding_actions"] >= 1
    assert all(row["ticker"] == "NVDA" for row in payload["top_onboarding_actions"])
    assert all(row["ticker"] == "NVDA" for row in payload["top_data_gaps"])
    assert payload["recommended_next_command_rows"][0]["Command"] == "make focus-price TICKER=NVDA"


def test_project_status_prefers_live_price_status_context_for_price_actions(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    pd.DataFrame(
        [
            {
                "run_timestamp": "2026-05-21T00:00:00+00:00",
                "ticker": "NVDA",
                "requested_start": "",
                "requested_end": "2026-05-21",
                "provider": "FakePriceSource",
                "status": "parse_error",
                "rows_fetched": 0,
                "rows_merged": 0,
                "error_category": "parse_error",
                "error_message": "NVDA: parse failed",
                "fallback_used": True,
                "recommended_action": "Run make focus-price TICKER=NVDA first. For batch planning, preview make price-refresh-loop DRY_RUN=1; if you choose to refresh this ticker, run make price-refresh TICKERS=NVDA; if the free refresh path fails, normalize verified downloaded OHLCV files into data/imports/prices.csv.",
                "focus_command": "make focus-price TICKER=NVDA",
                "example_command": "make onboarding",
                "target_file": "data/imports/prices.csv",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "price_update_status.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=3)

    top_action = payload["top_onboarding_actions"][0]
    assert top_action["ticker"] == "NVDA"
    assert top_action["status"] == "parse_error"
    assert top_action["reason"] == "NVDA: parse failed"
    assert top_action["example_command"] == "make price-normalize INPUT=data/raw/prices/NVDA.csv TICKER=NVDA SOURCE=yahoo_manual"
    assert payload["recommended_next_command_rows"][0]["Reason"] == "NVDA: parse failed"
    assert payload["recommended_next_command_rows"][0]["SourceContext"] == "data/imports/prices.csv"
    assert payload["recommended_next_command_rows"][0]["FreshnessContext"] == "2026-05-21"


def test_project_status_does_not_let_successful_price_status_hide_remaining_price_work(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    pd.DataFrame(
        [
            {
                "run_timestamp": "2026-05-21T00:00:00+00:00",
                "ticker": "NVDA",
                "requested_start": "",
                "requested_end": "2026-05-21",
                "provider": "FakePriceSource",
                "status": "fetched",
                "rows_fetched": 1,
                "rows_merged": 1,
                "error_category": "",
                "error_message": "",
                "fallback_used": False,
                "recommended_action": "No action needed; remote rows were merged into local prices.",
                "focus_command": float("nan"),
                "example_command": float("nan"),
                "target_file": "data/prices.csv",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "price_update_status.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=3)

    top_action = payload["top_onboarding_actions"][0]
    assert top_action["ticker"] == "NVDA"
    assert top_action["recommended_action"].startswith("Run make focus-price TICKER=NVDA")
    assert top_action["focus_command"] == "make focus-price TICKER=NVDA"
    rendered_commands = " ".join(row["Command"] for row in payload["recommended_next_command_rows"])
    assert "nan" not in rendered_commands.lower()


def test_project_status_normalizes_legacy_raw_price_example_command(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    pd.DataFrame(
        [
            {
                "run_timestamp": "2026-05-21T00:00:00+00:00",
                "ticker": "NVDA",
                "requested_start": "",
                "requested_end": "2026-05-21",
                "provider": "FakePriceSource",
                "status": "parse_error",
                "rows_fetched": 0,
                "rows_merged": 0,
                "error_category": "parse_error",
                "error_message": "NVDA: parse failed",
                "fallback_used": True,
                "recommended_action": "Run make focus-price TICKER=NVDA first. For batch planning, preview make price-refresh-loop DRY_RUN=1; if you choose to refresh this ticker, run make price-refresh TICKERS=NVDA; if the free refresh path fails, normalize verified downloaded OHLCV files into data/imports/prices.csv.",
                "focus_command": "make focus-price TICKER=NVDA",
                "example_command": "python3 -m src.data_update --tickers NVDA",
                "target_file": "data/imports/prices.csv",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "price_update_status.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=3)

    top_action = payload["top_onboarding_actions"][0]
    assert top_action["example_command"] == "make price-normalize INPUT=data/raw/prices/NVDA.csv TICKER=NVDA SOURCE=yahoo_manual"


def test_project_status_normalizes_legacy_raw_price_action_text(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    pd.DataFrame(
        [
            {
                "run_timestamp": "2026-05-21T00:00:00+00:00",
                "ticker": "NVDA",
                "requested_start": "",
                "requested_end": "2026-05-21",
                "provider": "FakePriceSource",
                "status": "parse_error",
                "rows_fetched": 0,
                "rows_merged": 0,
                "error_category": "parse_error",
                "error_message": "NVDA: parse failed",
                "fallback_used": True,
                "recommended_action": "Run make focus-price TICKER=NVDA, or run python3 -m src.data_update --tickers NVDA and normalize verified downloaded OHLCV files into data/imports/prices.csv.",
                "focus_command": "make focus-price TICKER=NVDA",
                "example_command": "make price-normalize INPUT=data/raw/prices/NVDA.csv TICKER=NVDA SOURCE=yahoo_manual",
                "target_file": "data/imports/prices.csv",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "price_update_status.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=3)

    top_action = payload["top_onboarding_actions"][0]
    assert "make price-refresh-loop DRY_RUN=1" in top_action["recommended_action"]
    assert "make price-refresh TICKERS=NVDA" in top_action["recommended_action"]
    assert "python3 -m src.data_update --tickers NVDA" not in top_action["recommended_action"]


def test_project_status_full_price_coverage_uses_short_history_next_step():
    rows = project_status._recommended_next_command_rows(
        [
            {
                "dataset": "prices",
                "ticker": "AIAI",
                "reason": "This ticker has only 9 verified local price rows.",
                "focus_command": "make focus-price TICKER=AIAI",
                "example_command": "make price-refresh TICKERS=AIAI",
            }
        ],
        [],
        [],
        price_coverage_complete=True,
    )

    commands = [row["Command"] for row in rows]
    assert "make price-refresh-loop DRY_RUN=1" not in commands
    assert rows[0]["Step"] == "Review short price-history blocker (AIAI)"
    assert rows[0]["Command"] == "make focus-price TICKER=AIAI"
    assert rows[1]["Command"] == "make trusted-data-pilot-candidates TOP_N=10"


def test_project_status_optional_context_next_step_does_not_sound_required():
    rows = project_status._recommended_next_command_rows(
        [
            {
                "dataset": "earnings",
                "ticker": "AACI",
                "reason": "No local earnings row is configured.",
                "focus_command": "make templates",
                "example_command": "make templates",
            }
        ],
        [],
        [],
    )

    assert rows[0]["Step"] == "Dry-run optional context source ladder (AACI)"
    assert rows[0]["Command"] == "make optional-context-source-ladder-queue TOP_N=10"
    assert "candidate context" in rows[0]["Reason"]
    assert "do not unlock optional readiness" in rows[0]["Reason"]
    assert "optional context source ladder" in rows[0]["SourceContext"]
    assert "local import templates only after a trusted source row exists" in rows[0]["SourceContext"]
    assert "candidate_context_only rows remain locked" in rows[0]["FreshnessContext"]
    assert "Fix top earnings blocker" not in rows[0]["Step"]


def test_project_status_surfaces_staged_fundamentals_follow_through_in_next_steps(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    imports_dir = tmp_path / "data" / "imports"
    imports_dir.mkdir()
    pd.DataFrame(
        [
            {
                "ticker": "AMD",
                "theme": "AI",
                "sector": "Semis",
                "revenue": 100,
                "revenue_growth": 0.2,
                "eps": 1.0,
                "free_cash_flow": 10,
                "fcf": 10,
                "fcf_margin": 0.1,
                "profit_margin": 0.2,
                "operating_margin": 0.15,
                "gross_margin": 0.3,
                "ebitda": 15,
                "cash": 20,
                "debt": 5,
                "net_debt": -15,
                "shares_outstanding": 100,
                "pe_ratio": 25,
                "trailing_pe": 24,
                "forward_pe": 22,
                "price_to_book": 3,
                "market_cap": 1000,
                "enterprise_value": 1020,
                "debt_to_equity": 0.4,
                "source": "sec_companyfacts",
                "as_of_date": "2025-12-31",
                "sec_cik": "1",
                "sec_form": "10-K",
                "sec_filed_date": "2026-02-01",
                "sec_accession": "0001",
                "sec_fact_warnings": "",
                "sec_entity_name": "AMD INC",
            }
        ]
    ).to_csv(imports_dir / "fundamentals.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=4)

    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert "make imports-validate" in commands
    staged_row = next(row for row in payload["recommended_next_command_rows"] if row["Command"] == "make imports-validate")
    assert staged_row["Step"] == "Review fundamentals import file"
    assert "apply only after validation passes, preview scope is intended, and rejected rows are zero" in staged_row["Reason"]
    assert "then make imports-apply" not in staged_row["Reason"]
    assert staged_row["SourceContext"] == "data/imports/fundamentals.csv"
    assert staged_row["FreshnessContext"]


def test_project_status_surfaces_fundamentals_input_path_when_sec_user_agent_missing(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    data_dir = tmp_path / "data"
    outputs_dir = tmp_path / "outputs"
    data_dir.mkdir()
    outputs_dir.mkdir()
    (tmp_path / "config.yaml").write_text(Path("config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    pd.DataFrame(
        [
            {
                "ticker": "NVDA",
                "date": f"2026-01-{day:02d}",
                "open": 10 + day,
                "high": 11 + day,
                "low": 9 + day,
                "close": 10 + day,
                "volume": 1000 + day,
            }
            for day in range(1, 23)
        ]
    ).to_csv(data_dir / "prices.csv", index=False)
    pd.DataFrame([{"ticker": "NVDA", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"}]).to_csv(
        data_dir / "universe.csv",
        index=False,
    )
    pd.DataFrame([{"ticker": "NVDA", "shares": 1, "primarypurpose": "Momentum Leader"}]).to_csv(
        data_dir / "holdings.csv",
        index=False,
    )
    pd.DataFrame([{"ticker": "NVDA", "theme": "AI"}]).to_csv(data_dir / "fundamentals.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=5)

    input_path_row = next(
        row for row in payload["recommended_next_command_rows"] if row["Step"] == "Choose fundamentals input path"
    )
    assert input_path_row["Command"] == "make templates"
    assert "SEC_USER_AGENT is not configured" in input_path_row["Reason"]
    assert "data/imports/fundamentals.csv" in input_path_row["Reason"]
    assert input_path_row["SourceContext"] == "SEC_USER_AGENT or data/imports/fundamentals.csv"
    assert "credential/manual import state" in input_path_row["FreshnessContext"]


def test_project_status_combines_staged_fundamentals_and_peer_imports_into_one_follow_through(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    imports_dir = tmp_path / "data" / "imports"
    imports_dir.mkdir()
    pd.DataFrame(
        [
            {
                "ticker": "AMD",
                "theme": "AI",
                "sector": "Semis",
                "revenue": 100,
                "revenue_growth": 0.2,
                "eps": 1.0,
                "free_cash_flow": 10,
                "fcf": 10,
                "fcf_margin": 0.1,
                "profit_margin": 0.2,
                "operating_margin": 0.15,
                "gross_margin": 0.3,
                "ebitda": 15,
                "cash": 20,
                "debt": 5,
                "net_debt": -15,
                "shares_outstanding": 100,
                "pe_ratio": 25,
                "trailing_pe": 24,
                "forward_pe": 22,
                "price_to_book": 3,
                "market_cap": 1000,
                "enterprise_value": 1020,
                "debt_to_equity": 0.4,
                "source": "sec_companyfacts",
                "as_of_date": "2025-12-31",
                "sec_cik": "1",
                "sec_form": "10-K",
                "sec_filed_date": "2026-02-01",
                "sec_accession": "0001",
                "sec_fact_warnings": "",
                "sec_entity_name": "AMD INC",
            }
        ]
    ).to_csv(imports_dir / "fundamentals.csv", index=False)
    pd.DataFrame(
        [
            {
                "ticker": "NVDA",
                "peer_ticker": "AMD",
                "peer_group": "ai_semis",
                "sector": "Semis",
                "industry": "Semiconductors",
                "source": "manual",
                "as_of_date": "2026-05-22",
            }
        ]
    ).to_csv(imports_dir / "peers.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=4)

    staged_rows = [row for row in payload["recommended_next_command_rows"] if row["Command"] == "make imports-validate"]
    assert len(staged_rows) == 1
    staged_row = staged_rows[0]
    assert staged_row["Step"] == "Review import files"
    assert "data/imports/fundamentals.csv" in staged_row["Reason"]
    assert "data/imports/peers.csv" in staged_row["Reason"]
    assert "fundamentals and peers" in staged_row["Reason"]
    assert "apply only after validation passes, preview scope is intended, and rejected rows are zero" in staged_row["Reason"]
    assert "then make imports-apply" not in staged_row["Reason"]


def test_project_status_normalizes_legacy_parse_error_reason_from_price_status(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    pd.DataFrame(
        [
            {
                "run_timestamp": "2026-05-21T00:00:00+00:00",
                "ticker": "NVDA",
                "requested_start": "",
                "requested_end": "2026-05-21",
                "provider": "FakePriceSource",
                "status": "parse_error",
                "rows_fetched": 0,
                "rows_merged": 0,
                "error_category": "parse_error",
                "error_message": "NVDA: update failed (Error tokenizing data. C error: Expected 1 fields in line 6, saw 2\n)",
                "fallback_used": True,
                "recommended_action": "Retry later or use the manual price import draft workflow in data/imports/prices.csv.",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "price_update_status.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=3)

    assert payload["recommended_next_command_rows"][0]["Reason"] == "NVDA: provider rows could not be parsed cleanly (Expected 1 fields in line 6, saw 2)"


def test_project_status_write_output_persists_machine_readable_files(tmp_path: Path):
    _write_minimal_local_data(tmp_path)

    payload = write_project_status_output(tmp_path, top_n=3)
    outputs_dir = tmp_path / "outputs"

    json_path = outputs_dir / "project_status.json"
    summary_path = outputs_dir / "project_status_summary.csv"
    top_actions_path = outputs_dir / "project_status_top_actions.csv"
    next_steps_path = outputs_dir / "project_status_next_steps.csv"
    purpose_summary_path = outputs_dir / "purpose_evaluation_summary.csv"

    assert json_path.exists()
    assert summary_path.exists()
    assert top_actions_path.exists()
    assert next_steps_path.exists()
    assert purpose_summary_path.exists()
    assert payload["written_files"]["project_status_json"] == str(json_path)
    assert payload["written_files"]["purpose_evaluation_summary"] == str(purpose_summary_path)

    written_payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert written_payload["summary"]["tickers_total"] == 1
    assert written_payload["coverage_contract_version"] == 1
    assert written_payload["coverage_populations"]["working_universe"]["total"] == 1

    summary_frame = pd.read_csv(summary_path)
    assert summary_frame.iloc[0]["tickers_total"] == 1
    assert summary_frame.iloc[0]["working_universe_total"] == 1
    assert summary_frame.iloc[0]["saved_readiness_status"] == "unavailable"

    actions_frame = pd.read_csv(top_actions_path)
    assert actions_frame.iloc[0]["focus_command"] == "make focus-price TICKER=NVDA"

    next_steps_frame = pd.read_csv(next_steps_path)
    assert next_steps_frame.iloc[0]["Command"] == "make focus-price TICKER=NVDA"
    assert "SourceContext" in next_steps_frame.columns
    assert "FreshnessContext" in next_steps_frame.columns
    assert next_steps_frame["SourceContext"].fillna("").str.len().gt(0).any()
    assert next_steps_frame["FreshnessContext"].fillna("").str.len().gt(0).any()


def test_project_status_human_output_surfaces_focus_and_exact_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    _write_minimal_local_data(tmp_path)

    argv_before = sys.argv[:]
    sys.argv = ["python", "--project-root", str(tmp_path), "--top-n", "2"]
    try:
        main()
        output = capsys.readouterr().out.lower()
    finally:
        sys.argv = argv_before

    assert "continuation gate: inspection_required" in output
    assert "continuation-safe next action: make readiness-preview top_n=20" in output
    assert "top locked inputs to review" not in output
    assert "first read:" in output
    assert "ready in saved snapshot:" in output
    assert "still blocked: trusted fundamentals, peer mappings, earnings, and analyst estimates" in output
    assert "best next proof: make readiness-preview top_n=20" in output
    assert "details below are capped and copy-only" in output
    assert "make price-normalize" not in output
    assert "make focus-fundamentals" not in output
    assert "make sec-stage" not in output
    assert "make focus-price" not in output
    assert "source:" not in output
    assert "source readiness:" in output
    assert "make runbook-prices" not in output


def test_project_status_cli_check_uses_read_only_path(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    _write_minimal_local_data(tmp_path)

    argv_before = sys.argv[:]
    sys.argv = ["python", "--project-root", str(tmp_path), "--check", "--top-n", "2"]
    try:
        main()
        output = capsys.readouterr().out.lower()
    finally:
        sys.argv = argv_before

    assert "project status summary" in output
    assert "first read:" in output
    assert "ready in saved snapshot:" in output
    assert "best next proof: make readiness-preview top_n=20" in output
    assert "missing-data steps:" in output
    assert "research-purpose groups:" in output
    assert "onboarding actions:" not in output
    assert "purpose evaluation groups:" not in output
    assert "wrote:" not in output


def test_project_status_cli_prints_selected_profile_context_and_matching_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    default_data = tmp_path / "data"
    default_outputs = tmp_path / "outputs"
    local_data_staging = tmp_path / "local-data-staging"
    local_outputs_staging = tmp_path / "local-outputs-staging"
    default_data.rename(local_data_staging)
    default_outputs.rename(local_outputs_staging)
    (tmp_path / "data").mkdir()
    (tmp_path / "outputs").mkdir()
    local_data_staging.rename(tmp_path / "data/local")
    local_outputs_staging.rename(tmp_path / "outputs/local")
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")

    main(["--project-root", str(tmp_path), "--check", "--top-n", "2"])
    output = capsys.readouterr().out

    assert "Profile: Local Research (local)" in output
    assert "Saved readiness coverage: price=1/2; fundamentals=1/2; DCF=1/2; peers=0/2" in output
    assert "data: data/local" in output
    assert "outputs: outputs/local" in output


def test_project_status_human_output_names_actionable_peer_blocker(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "ARM", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": False},
            {"ticker": "NVDA", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": True},
        ]
    ).to_csv(tmp_path / "data" / "reports" / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "priority": 3,
                "ticker": "ARM",
                "dataset": "peers",
                "status": "missing_or_incomplete",
                "reason": "No local peer mapping is configured for this ticker.",
                "recommended_action": "Run make focus-peers TICKER=ARM first.",
                "focus_command": "make focus-peers TICKER=ARM",
                "example_command": "make templates",
            },
        ]
    ).to_csv(tmp_path / "outputs" / "data_onboarding_actions.csv", index=False)
    pd.DataFrame(
        [
            {
                "Step": "Fix top peers blocker (ARM)",
                "Command": "make focus-peers TICKER=ARM",
                "Reason": "No local peer mapping is configured for this ticker.",
                "SourceContext": "data/imports/peers.csv",
                "FreshnessContext": "manual_input_needed",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)
    assert payload is not None

    project_status._print_human(payload)
    output = capsys.readouterr().out.lower()

    assert "best next proof: make focus-peers ticker=arm for the top peer-mapping blocker" in output
    assert "best next proof: make trusted-data-pilot-candidates" not in output
    assert "source-backed peer rows" in output


def test_project_status_filters_preview_available_source_actions_from_blocker_counts():
    rows = [
            {
                "dataset": "smh_holdings",
                "status": "preview_available",
                "focus_command": "make universe-preview-summary",
            },
        {
            "dataset": "fundamentals",
            "status": "partial",
            "focus_command": "make focus-fundamentals TICKER=AMD",
        },
    ]

    filtered = project_status._drop_preview_available_source_actions(rows)

    assert [row["dataset"] for row in filtered] == ["fundamentals"]


def test_project_status_labels_preview_available_source_command_as_review_boundary():
    rows = project_status._recommended_source_command_rows(
        [
            {
                "dataset": "smh_holdings",
                "status": "partial",
                "availability_status": "partial",
                "focus_command": "make universe-preview-summary",
                "target_file": "data/imports/universe.csv",
                "fallback_action": (
                    "Run make universe-preview-summary first; it tries the VanEck SMH page/download "
                    "and the StockAnalysis public holdings fallback."
                ),
            }
        ]
    )

    assert rows[0]["Step"] == "Advance SMH holdings source"
    assert rows[0]["Command"] == "make universe-preview-summary"
    assert (
        rows[0]["FreshnessContext"]
        == "preview available; apply only if canonical preview shows new or updated rows"
    )


def test_project_status_scope_and_risk_rows_keep_scope_before_context():
    rows = project_status._scope_and_risk_context_command_rows()
    rendered = " ".join(str(value) for row in rows for value in row.values()).lower()

    assert [row["Command"] for row in rows] == ["make universe-scope TOP_N=10", "make risk-context"]
    assert "choose safe universe scope" in rendered
    assert "scope before treating liquidity, correlation, or proxy-risk rows as usable context" in rendered
    assert "risk context is not a research conclusion" in rendered
    assert "does not refresh, import, apply, or infer missing values" in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered
    assert "broker" not in rendered


def test_project_status_cli_check_uses_fast_generated_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)

    def fail_full_payload(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("status-check should use generated artifacts before full recomputation")

    monkeypatch.setattr(project_status, "build_project_status_payload", fail_full_payload)

    argv_before = sys.argv[:]
    sys.argv = ["python", "--project-root", str(tmp_path), "--check", "--top-n", "2"]
    try:
        main()
        output = capsys.readouterr().out
    finally:
        sys.argv = argv_before

    assert "Project status summary:" in output
    assert "First read:" in output
    assert "Ready in saved snapshot: 1/2 price-ready, 1/2 fundamentals/input-ready, 1/2 operating-company DCF-ready, 0/2 peer-ready." in output
    assert "Saved fundamentals/input-ready tickers: 1/2" in output
    assert "Saved operating-company DCF-ready tickers: 1/2" in output
    assert "Best next proof: make readiness-preview TOP_N=20" in output
    assert "Read-only project snapshot." in output
    assert "Read-only operator snapshot." not in output
    assert "Commands below are copy-only local research helpers" in output
    assert "Recommended next local steps:" in output
    assert "inspect readiness evidence impact: make readiness-preview top_n=20" in output.lower()
    assert "inspect stale readiness impact" not in output.lower()
    assert "make trusted-data-pilot-candidates" not in output
    assert "Local folders:" in output
    assert "data: data" in output
    assert "outputs: outputs" in output
    assert str(tmp_path) not in output
    assert "Saved price-ready tickers: 1/2" in output
    assert "Saved operating-company DCF-ready tickers: 1/2" in output
    assert "Required data sources needing attention: 0" in output
    assert "Optional/manual lanes locked: 2" in output
    assert "make focus-fundamentals TICKER=AMD" not in output
    assert "generated CSV churn" not in output
    assert "Wrote:" not in output


def test_project_status_fast_check_normalizes_stale_generated_price_actions(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {
                "priority": 1,
                "ticker": "AMD",
                "dataset": "prices",
                "status": "missing_or_incomplete",
                "reason": "Only 2 verified local price rows are present.",
                "recommended_action": "Run make focus-price TICKER=AMD, or run make price-refresh TICKERS=AMD; if the free refresh path fails, normalize verified downloaded OHLCV files into data/imports/prices.csv.",
                "focus_command": "make focus-price TICKER=AMD",
                "example_command": "make price-normalize INPUT=data/raw/prices/AMD.csv TICKER=AMD SOURCE=yahoo_manual",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "data_onboarding_actions.csv", index=False)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    action = payload["top_onboarding_actions"][0]
    assert action["reason"] == "This ticker has only 2 verified local price rows."
    assert "make price-refresh-loop DRY_RUN=1" in action["recommended_action"]
    assert "make price-refresh TICKERS=AMD PROVIDER=auto" in action["recommended_action"]
    assert "configured FMP/Alpha Vantage/Finnhub" in action["recommended_action"]
    assert "only if every provider path fails" in action["recommended_action"]
    assert "free refresh path fails" not in action["recommended_action"]
    assert "or run make price-refresh" not in action["recommended_action"]


def test_project_status_fast_check_normalizes_stale_generated_next_steps(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {
                "Step": "Preview next capped missing-price batch",
                "Command": "make price-refresh-loop DRY_RUN=1",
                "Reason": "Preview the broad-universe price frontier first; manual import draft fallback remains available.",
                "SourceContext": "data/imports/prices.csv fallback plus optional auto price ladder",
                "FreshnessContext": "dry-run first; verify source/freshness and generated CSV churn after any refresh",
            },
            {
                "Step": "Open Price Coverage Bundle (Broader Queue) runbook",
                "Command": "make runbook-prices-broader",
                "Reason": "Unlock Monthly Picks for 5 tickers across this bundle.",
                "SourceContext": "data/imports/prices.csv",
                "FreshnessContext": "bundle generated from current onboarding outputs",
            },
            {
                "Step": "Review import drafts",
                "Command": "make imports-validate",
                "Reason": (
                    "Local import files already have rows in data/imports/fundamentals.csv. "
                    "Use make imports-validate, then make imports-preview, then make imports-apply, then make status "
                    "to confirm the live local fundamentals inputs."
                ),
                "SourceContext": "data/imports/fundamentals.csv",
                "FreshnessContext": "local import draft workflow rows present",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    command_row = payload["recommended_next_command_rows"][0]
    assert command_row["Step"] == "Preview next capped missing-price batch"
    assert (
        command_row["FreshnessContext"]
        == "dry-run first; verify source readiness notes and local CSV changes after any refresh"
    )
    assert "PROVIDER=auto" in command_row["Reason"]
    assert "configured FMP/Alpha Vantage/Finnhub" in command_row["Reason"]
    assert "manual import file fallback" in command_row["Reason"]
    assert "manual import draft fallback" not in command_row["Reason"]
    assert "optional Yahoo refresh" not in command_row["SourceContext"]
    assert "configured FMP/Alpha Vantage/Finnhub" in command_row["SourceContext"]
    assert "generated CSV churn" not in command_row["FreshnessContext"]
    assert payload["recommended_next_command_rows"][1]["Command"] == "make trusted-data-pilot-candidates TOP_N=10"
    guided_row = payload["recommended_next_command_rows"][2]
    assert guided_row["Step"] == "Open Price Coverage Guided Data Batch (Broader Queue)"
    assert guided_row["Reason"] == "Make Monthly Picks available for 5 tickers across this guided data batch."
    assert guided_row["FreshnessContext"] == "guided batch generated from current onboarding outputs"
    pilot_row = payload["recommended_next_command_rows"][1]
    assert pilot_row["Step"] == "Rank trusted data pilot candidates"
    assert "Rank current operating-company blockers first" in pilot_row["Reason"]
    assert "make trusted-data-pilot-packet TICKER=<ticker>" in pilot_row["Reason"]
    assert "make the full universe analysis-ready at once" in pilot_row["Reason"]
    assert "unlock the full universe" not in pilot_row["Reason"]
    assert pilot_row["FreshnessContext"] == "read-only ranking; run before importing trusted fundamentals or peer rows"
    import_row = next(row for row in payload["recommended_next_command_rows"] if row["Command"] == "make imports-validate")
    assert import_row["Step"] == "Review import files"
    assert "Local import files already have rows" in import_row["Reason"]
    assert "apply only after validation passes, preview scope is intended, and rejected rows are zero" in import_row["Reason"]
    assert "then make imports-apply" not in import_row["Reason"]
    assert "run make imports-apply after previewing" not in import_row["Reason"].lower()
    assert "import files" in import_row["Reason"]
    assert "import drafts" not in import_row["Reason"]
    assert import_row["FreshnessContext"] == "local import files present; preview before apply"


def test_project_status_fast_check_drops_missing_price_batch_when_coverage_is_complete(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": False},
            {"ticker": "AMD", "price_ready": True, "momentum_ready": False, "dcf_ready": False, "peer_ready": False},
        ]
    ).to_csv(tmp_path / "data" / "reports" / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "Step": "Preview next capped missing-price batch",
                "Command": "make price-refresh-loop DRY_RUN=1",
                "Reason": "Preview the broad-universe price frontier first.",
            },
            {
                "Step": "Fix top prices blocker (AMD)",
                "Command": "make focus-price TICKER=AMD",
                "Reason": "This ticker has only 9 verified local price rows.",
            },
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert "make price-refresh-loop DRY_RUN=1" not in commands
    assert commands[0] == "make focus-price TICKER=AMD"
    assert commands[1] == "make trusted-data-pilot-candidates TOP_N=10"


def test_project_status_fast_check_pivots_from_reviewed_non_actionable_price_history(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": False},
            {"ticker": "AMD", "price_ready": True, "momentum_ready": False, "dcf_ready": False, "peer_ready": False},
        ]
    ).to_csv(tmp_path / "data" / "reports" / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "priority": 1,
                "ticker": "AMD",
                "dataset": "prices",
                "status": "missing_or_incomplete",
                "reason": "This ticker has only 9 verified local price rows.",
                "recommended_action": "Run make focus-price TICKER=AMD first.",
                "focus_command": "make focus-price TICKER=AMD",
                "example_command": "make price-normalize INPUT=data/raw/prices/AMD.csv TICKER=AMD SOURCE=yahoo_manual",
            },
        ]
    ).to_csv(tmp_path / "outputs" / "data_onboarding_actions.csv", index=False)
    pd.DataFrame(
        [
            {
                "Step": "Review short price-history blocker (AMD)",
                "Command": "make focus-price TICKER=AMD",
                "Reason": "This ticker has only 9 verified local price rows.",
                "SourceContext": "data/imports/prices.csv",
                "FreshnessContext": "insufficient_history",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)
    (tmp_path / "data" / "reviewed_batch_proofs.csv").write_text(
        "batch_id,lane,tickers,final_outcome,changed_tickers,notes\n"
        "RB-PRICE-AMD,price_coverage,AMD,still_blocked,none,"
        "\"AMD public provider path already tried; do not retry without new verified OHLCV source.\"\n",
        encoding="utf-8",
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert "make trusted-data-pilot-candidates TOP_N=10" in commands
    assert "make focus-price TICKER=AMD" not in commands
    assert payload["top_onboarding_actions"] == []


def test_project_status_fast_check_pivots_from_reviewed_non_actionable_fundamentals(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "AACB", "price_ready": True, "momentum_ready": True, "dcf_ready": False, "peer_ready": False},
            {"ticker": "NVDA", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": False},
        ]
    ).to_csv(tmp_path / "data" / "reports" / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "priority": 2,
                "ticker": "AACB",
                "dataset": "fundamentals",
                "status": "missing_or_incomplete",
                "reason": "DCF inputs are still incomplete: free_cash_flow, revenue, fcf_margin.",
                "recommended_action": "Run make focus-fundamentals TICKER=AACB first.",
                "focus_command": "make focus-fundamentals TICKER=AACB",
                "example_command": "make sec-stage TICKERS=AACB",
            },
        ]
    ).to_csv(tmp_path / "outputs" / "data_onboarding_actions.csv", index=False)
    pd.DataFrame(
        [
            {
                "Step": "Fix top fundamentals blocker (AACB)",
                "Command": "make focus-fundamentals TICKER=AACB",
                "Reason": "DCF inputs are still incomplete: free_cash_flow, revenue, fcf_margin.",
                "SourceContext": "data/imports/fundamentals.csv",
                "FreshnessContext": "missing_or_incomplete",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)
    (tmp_path / "data" / "reviewed_batch_proofs.csv").write_text(
        "batch_id,lane,tickers,final_outcome,changed_tickers,notes\n"
        "RB-FUND-AACB,fundamentals,AACB,still_blocked,none,"
        "\"AACB SEC/yfinance source ladder already reviewed; wait for new provider data or reviewed manual rows.\"\n",
        encoding="utf-8",
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert commands[0] == "make trusted-data-pilot-candidates TOP_N=10"
    assert "make focus-fundamentals TICKER=AACB" not in commands
    assert payload["top_onboarding_actions"] == []


def test_project_status_fast_check_pivots_when_dcf_source_ladder_has_no_unreviewed_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    _write_fast_status_artifacts(tmp_path)
    monkeypatch.setattr(project_status, "_dcf_source_ladder_has_unreviewed_rows", lambda _root, _data_path: False)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert commands[0] == "make provider-setup-checklist"
    assert commands[1] == "make universe-scope TOP_N=10"
    assert commands[2] == "make risk-context"
    assert "make trusted-data-pilot-candidates TOP_N=10" not in commands
    assert "make focus-fundamentals TICKER=AMD" not in commands
    assert "make runbook-fundamentals-broader" not in commands
    assert payload["top_onboarding_actions"] == []


def test_project_status_fast_check_pivots_when_trusted_data_shortlist_is_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    _write_fast_status_artifacts(tmp_path)
    monkeypatch.setattr(project_status, "_trusted_data_pilot_has_candidates", lambda _root, top_n=10: False)
    monkeypatch.setattr(project_status, "_price_coverage_complete", lambda _summary: True)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert commands[0] == "make provider-setup-checklist"
    assert commands[1] == "make universe-scope TOP_N=10"
    assert commands[2] == "make risk-context"
    assert "make trusted-data-pilot-candidates TOP_N=10" not in commands


def test_project_status_routes_exhausted_proof_queues_to_workflow_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    _write_fast_status_artifacts(tmp_path)
    monkeypatch.setattr(project_status, "_dcf_source_ladder_has_unreviewed_rows", lambda _root, _data_path: False)
    pd.DataFrame([], columns=["Step", "Command", "Reason"]).to_csv(
        tmp_path / "outputs" / "project_status_next_steps.csv",
        index=False,
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert commands[0] == "make provider-setup-checklist"
    assert commands[1] == "make universe-scope TOP_N=10"
    assert commands[2] == "make risk-context"
    assert "make trusted-data-pilot-candidates TOP_N=10" not in commands
    assert payload["recommended_next_command_rows"][0]["Step"] == "Review provider setup checklist"
    assert payload["recommended_next_command_rows"][1]["Step"] == "Choose safe universe scope"
    assert payload["recommended_next_command_rows"][2]["Step"] == "Review risk context readiness"
    assert payload["top_onboarding_actions"] == []


def test_project_status_human_output_uses_workflow_evidence_when_proof_queues_are_exhausted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    monkeypatch.setattr(project_status, "_dcf_source_ladder_has_unreviewed_rows", lambda _root, _data_path: False)
    pd.DataFrame([], columns=["Step", "Command", "Reason"]).to_csv(
        tmp_path / "outputs" / "project_status_next_steps.csv",
        index=False,
    )
    (tmp_path / "outputs" / "session_source_preflight.json").write_text(
        json.dumps(
            {
                "source_activation_console_v2": {
                    "operator_summary": {
                        "can_run_now": ["coverage_workflow_evidence"],
                        "needs_setup": ["fmp", "alpha_vantage", "finnhub"],
                        "avoid_repeating": ["fundamentals_share_count_source_ladder"],
                        "next_step": "make source-activation-guide",
                        "next_step_reason": "Current blockers already have reviewed non-actionable proof.",
                    },
                    "free_tier_batch_limits": {
                        "fmp": {"recommended_daily_request_limit": 250, "recommended_batch_size": 25},
                        "alpha_vantage": {"recommended_daily_request_limit": 25, "recommended_batch_size": 5},
                        "finnhub": {"recommended_daily_request_limit": 60, "recommended_batch_size": 10},
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)
    assert payload is not None
    assert payload["source_operator_summary"]["needs_setup"] == ["fmp", "alpha_vantage", "finnhub"]

    project_status._print_human(payload)
    output = capsys.readouterr().out.lower()

    assert "required data sources needing attention: 0" in output
    assert "optional provider setup gaps: 3 (fmp, alpha_vantage, finnhub)" in output
    assert "best next proof: make provider-setup-checklist" in output
    assert "best next proof: make trusted-data-pilot-candidates" not in output
    assert "choose safe universe scope: make universe-scope top_n=10" in output
    assert "review risk context readiness: make risk-context" in output
    assert "source setup to unlock more: fmp, alpha_vantage, finnhub" in output
    assert "free-tier limits: fmp<=250/day and <=25/run" in output
    assert "alpha_vantage<=25/day and <=5/run" in output
    assert "finnhub<=60/day and <=10/run" in output
    assert "configure first provider: fmp_api_key" in output
    assert "reviewed one-ticker smoke after setup: make fmp-smoke ticker=<ticker>" in output
    assert "avoid repeating now: fundamentals/share-count source ladder" in output
    assert "avoid repeating now: fundamentals_share_count_source_ladder" not in output


@pytest.mark.parametrize(
    "source_operator_summary",
    (
        None,
        {},
        {"needs_setup": "fmp"},
        {"needs_setup": None},
        {"needs_setup": 0},
        {"needs_setup": False},
    ),
)
def test_project_status_fmp_stage_fails_closed_without_recorded_provider_state(
    source_operator_summary,
):
    rows = project_status._remaining_public_stage_rows(
        {
            "tickers_total": 10,
            "tickers_with_prices": 2,
            "tickers_usable_for_momentum": 2,
            "tickers_fundamentals_ready": 1,
            "tickers_dcf_ready": 1,
            "tickers_peer_ready": 0,
            "data_gaps": 8,
            "data_sources_optional_locked": 3,
        },
        source_operator_summary=source_operator_summary,
        git_status_line="## main...origin/main",
    )
    stage = next(row for row in rows if row["Stage"] == "FMP provider activation")

    assert stage["State"] == "source_status_review_required"
    assert stage["Diagnostic State"] == "source_status_unavailable"
    assert "not established from saved session status" in stage["Evidence"]
    assert stage["Next Action"] == "Run make provider-setup-checklist to inspect current local setup."
    assert "appears configured" not in " ".join(stage.values())


@pytest.mark.parametrize(
    ("needs_setup", "expected_state", "expected_diagnostic"),
    (
        (["fmp", "alpha_vantage", "finnhub"], "awaiting_external_setup", "external_key_required"),
        (["alpha_vantage", "finnhub"], "configured_smoke_required", "configured_smoke_required"),
        ([], "configured_smoke_required", "configured_smoke_required"),
    ),
)
def test_project_status_fmp_stage_preserves_explicit_saved_provider_states(
    needs_setup,
    expected_state,
    expected_diagnostic,
):
    rows = project_status._remaining_public_stage_rows(
        {
            "tickers_total": 10,
            "tickers_with_prices": 2,
            "tickers_usable_for_momentum": 2,
            "tickers_fundamentals_ready": 1,
            "tickers_dcf_ready": 1,
            "tickers_peer_ready": 0,
            "data_gaps": 8,
            "data_sources_optional_locked": 3,
        },
        source_operator_summary={"needs_setup": needs_setup},
        git_status_line="## main...origin/main",
    )
    stage = next(row for row in rows if row["Stage"] == "FMP provider activation")

    assert stage["State"] == expected_state
    assert stage["Diagnostic State"] == expected_diagnostic


@pytest.mark.parametrize("needs_setup", (None, 0, False))
def test_project_status_human_output_fails_closed_on_malformed_saved_provider_state(
    needs_setup,
    capsys: pytest.CaptureFixture[str],
):
    payload = {
        "summary": {
            "data_sources_available": 0,
            "data_sources_total": 0,
            "data_sources_needing_attention": 0,
            "data_sources_optional_locked": 0,
            "data_gaps": 0,
            "tickers_with_prices": 0,
            "tickers_total": 0,
            "tickers_usable_for_momentum": 0,
            "tickers_fundamentals_ready": 0,
            "tickers_dcf_ready": 0,
            "tickers_peer_ready": 0,
            "onboarding_actions": 0,
            "critical_actions": 0,
            "purpose_evaluation_groups": 0,
            "purpose_evaluation_active_groups": 0,
        },
        "warnings": [],
        "source_operator_summary": {"needs_setup": needs_setup},
        "remaining_public_stage_rows": [
            {
                "Stage": "FMP provider activation",
                "State": "source_status_review_required",
                "Diagnostic State": "source_status_unavailable",
                "Evidence": "FMP configuration is not established from saved session status.",
                "Next Action": "Run make provider-setup-checklist to inspect current local setup.",
            }
        ],
        "workflow_continuation": {},
        "recommended_next_command_rows": [],
        "top_onboarding_actions": [],
    }

    project_status._print_human(payload)
    output = capsys.readouterr().out.lower()

    assert "optional provider setup gaps:" not in output
    assert "source setup to unlock more:" not in output
    assert "fmp provider activation: source_status_review_required" in output


def test_project_status_stage_map_classifies_remaining_public_items(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    monkeypatch.setattr(
        project_status,
        "_git_status_line",
        lambda _root: "## main...origin/main",
    )
    monkeypatch.setattr(project_status, "_dcf_source_ladder_has_unreviewed_rows", lambda _root, _data_path: False)
    monkeypatch.setattr(project_status, "_trusted_data_pilot_has_candidates", lambda _root, top_n=10: False)
    monkeypatch.setattr(project_status, "_price_coverage_complete", lambda _summary: True)
    (tmp_path / "outputs" / "session_source_preflight.json").write_text(
        json.dumps(
            {
                "source_activation_console_v2": {
                    "operator_summary": {
                        "can_run_now": ["coverage_workflow_evidence"],
                        "needs_setup": ["fmp", "alpha_vantage", "finnhub"],
                        "avoid_repeating": ["fundamentals_share_count_source_ladder"],
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)
    assert payload is not None
    stage_rows = payload["remaining_public_stage_rows"]
    stage_names = [row["Stage"] for row in stage_rows]

    assert stage_names[:4] == [
        "LinkedIn publish",
        "Hosted Streamlit demo",
        "FMP provider activation",
        "Peer readiness upgrade",
    ]
    assert stage_rows[0]["State"] == "manual_share_verification_required"
    assert "make public-check" in stage_rows[0]["Next Action"]
    assert "separate owner authorization" in stage_rows[0]["Next Action"]
    assert "ready_for_manual_share" not in stage_rows[0].values()
    assert stage_rows[1]["State"] == "awaiting_external_setup"
    assert stage_rows[1]["Diagnostic State"] == "external_account_required"
    assert stage_rows[2]["State"] == "awaiting_external_setup"
    assert stage_rows[2]["Diagnostic State"] == "external_key_required"
    assert stage_rows[2]["Next Action"] == "Set FMP_API_KEY outside the repo, then run one reviewed ticker smoke."
    assert stage_rows[3]["State"] == "awaiting_reviewed_source"
    assert stage_rows[3]["Diagnostic State"] == "source_gated"
    assert "29/3541 peer-ready" not in " ".join(str(value) for row in stage_rows for value in row.values())
    assert any(row["Stage"] == "Source-proof queues" and row["State"] == "awaiting_source_change" for row in stage_rows)
    ux_row = next(row for row in stage_rows if row["Stage"] == "Public UX polish")
    assert "make public-ux-review-checklist-json" in ux_row["Next Action"]
    assert "make public-ux-review-notes-check" in ux_row["Next Action"]
    assert "machine-readable" in ux_row["Next Action"]
    assert any(row["Stage"] == "Generated artifacts" and row["State"] == "excluded_by_default" for row in stage_rows)

    project_status._print_human(payload)
    output = capsys.readouterr().out.lower()
    assert "remaining public/product stages:" in output
    assert "hosted streamlit demo: awaiting_external_setup" in output
    assert "diagnostic: external_account_required" in output
    assert "fmp provider activation: awaiting_external_setup" in output
    assert "source-proof queues: awaiting_source_change" in output
    assert "overall workflow: continue_with_pending_dependencies" in output
    assert "make public-ux-review-checklist-json" in output
    assert "make public-ux-review-notes-check" in output


def test_project_status_stage_map_does_not_call_github_synced_when_branch_is_ahead():
    rows = project_status._remaining_public_stage_rows(
        {
            "tickers_total": 3541,
            "tickers_with_prices": 3541,
            "tickers_usable_for_momentum": 3538,
            "tickers_fundamentals_ready": 2810,
            "tickers_dcf_ready": 2693,
            "tickers_peer_ready": 29,
            "data_gaps": 207,
            "data_sources_optional_locked": 3,
        },
        source_operator_summary={
            "needs_setup": ["fmp", "alpha_vantage", "finnhub"],
            "avoid_repeating": ["fundamentals_share_count_source_ladder"],
        },
        trusted_data_pilot_has_candidates=False,
        price_coverage_complete=True,
        git_status_line=(
            "## codex/personal-research-mode-mvp..."
            "origin/codex/personal-research-mode-mvp [ahead 10]"
        ),
    )

    linkedin_row = rows[0]
    assert linkedin_row["Stage"] == "LinkedIn publish"
    assert linkedin_row["State"] == "needs_github_sync"
    assert "ahead 10" in linkedin_row["Evidence"]
    assert "codex/personal-research-mode-mvp" in linkedin_row["Next Action"]
    assert "separate owner authorization" in linkedin_row["Next Action"]
    assert "git push origin main" not in linkedin_row["Next Action"]
    assert "GitHub is synced" not in linkedin_row["Evidence"]


def test_project_status_labels_an_aligned_feature_branch_as_draft_engineering_preview():
    """Catches feature-branch sync being promoted as a stable default-branch share."""

    stage = project_status._linkedin_stage_from_git_status(
        "## codex/personal-research-mode-mvp...origin/codex/personal-research-mode-mvp"
    )

    assert stage["State"] == "draft_engineering_preview"
    assert "Draft engineering preview" in stage["Evidence"]
    assert "default branch" in stage["Completion Gate"]
    assert "Post or update LinkedIn" not in stage["Next Action"]
    assert "ready_for_manual_share" not in stage.values()


def test_project_status_requires_public_gate_and_owner_review_on_aligned_default_branch():
    """Catches Git alignment alone being promoted into public-share readiness."""

    stage = project_status._linkedin_stage_from_git_status("## main...origin/main")

    assert stage["State"] == "manual_share_verification_required"
    assert "default branch" in stage["Evidence"]
    assert "does not prove" in stage["Evidence"]
    assert "make public-check" in stage["Next Action"]
    assert "separate owner authorization" in stage["Next Action"]
    assert "ready_for_manual_share" not in stage.values()


@pytest.mark.parametrize(
    "git_status_line",
    (
        None,
        "",
        "not a porcelain branch line",
        "## main",
        "## main...",
        "## main...origin/other",
        "## main...origin/main [gone]",
    ),
)
def test_project_status_fails_closed_when_git_branch_status_is_unavailable(git_status_line):
    """Catches unreadable or malformed Git state being called share-ready."""

    stage = project_status._linkedin_stage_from_git_status(git_status_line)

    assert stage["State"] == "needs_git_status_review"
    assert "unavailable" in stage["Evidence"].lower()
    assert "ready_for_manual_share" not in stage.values()


def test_project_status_never_labels_readiness_preview_as_a_reviewed_write(capsys):
    payload = {
        "profile_context": {},
        "summary": {
            "data_sources_available": 0,
            "data_sources_total": 0,
            "data_sources_needing_attention": 0,
            "data_sources_optional_locked": 0,
            "data_gaps": 0,
            "tickers_with_prices": 0,
            "tickers_total": 0,
            "tickers_usable_for_momentum": 0,
            "tickers_fundamentals_ready": 0,
            "tickers_dcf_ready": 0,
            "tickers_peer_ready": 0,
            "onboarding_actions": 0,
            "critical_actions": 0,
            "purpose_evaluation_groups": 0,
            "purpose_evaluation_active_groups": 0,
        },
        "warnings": [],
        "remaining_public_stage_rows": [],
        "workflow_continuation": {},
        "recommended_next_command_rows": [],
        "top_onboarding_actions": [],
        "top_dcf_input_actions": [],
        "source_operator_summary": {},
    }
    gate = ContinuationGate(
        state="inspection_only",
        next_safe_command="make readiness-preview TOP_N=20",
        reason="Working readiness is not tracked release evidence.",
        rebuild_command="make readiness-preview TOP_N=20",
        stop_rule="Do not start readiness writes.",
        suppress_execution=True,
    )

    project_status._print_human(payload, continuation_gate=gate)
    output = capsys.readouterr().out

    assert "Continuation-safe next action: make readiness-preview TOP_N=20" in output
    assert "readiness-preview TOP_N=20 requires an intentional reviewed write" not in output


def test_project_status_stage_map_uses_hosted_url_marker_as_manual_gate():
    rows = project_status._remaining_public_stage_rows(
        {
            "tickers_total": 3541,
            "tickers_with_prices": 3541,
            "tickers_usable_for_momentum": 3538,
            "tickers_fundamentals_ready": 2810,
            "tickers_dcf_ready": 2693,
            "tickers_peer_ready": 29,
            "data_gaps": 207,
            "data_sources_optional_locked": 3,
        },
        source_operator_summary={"needs_setup": ["fmp"]},
        trusted_data_pilot_has_candidates=False,
        price_coverage_complete=True,
        git_status_line="## main...origin/main",
        hosted_demo_url="https://example-stock-demo.streamlit.app",
    )

    hosted_row = next(row for row in rows if row["Stage"] == "Hosted Streamlit demo")
    assert hosted_row["State"] == "manual_verify_required"
    assert "https://example-stock-demo.streamlit.app" in hosted_row["Evidence"]
    assert "Open the hosted public URL" in hosted_row["Next Action"]
    assert "public-check" in hosted_row["Completion Gate"]


def test_project_status_hosted_url_reader_accepts_environment_marker(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOSTED_DEMO_URL", "https://env-stock-demo.streamlit.app")

    assert project_status._hosted_demo_url_for_root(tmp_path) == "https://env-stock-demo.streamlit.app"


def test_project_status_stage_map_separates_price_rows_from_price_ready():
    rows = project_status._remaining_public_stage_rows(
        {
            "tickers_total": 3541,
            "tickers_with_prices": 3541,
            "tickers_price_ready": 3540,
            "tickers_usable_for_momentum": 3538,
            "tickers_fundamentals_ready": 2810,
            "tickers_dcf_ready": 2693,
            "tickers_peer_ready": 29,
            "data_gaps": 207,
            "data_sources_optional_locked": 3,
        },
        source_operator_summary={"needs_setup": ["fmp"]},
        trusted_data_pilot_has_candidates=False,
        price_coverage_complete=True,
        git_status_line="## main...origin/main",
    )

    coverage_row = next(row for row in rows if row["Stage"] == "Coverage depth")
    assert "price rows 3541/3541" in coverage_row["Evidence"]
    assert "setup-ready prices 3540/3541" in coverage_row["Evidence"]
    assert "momentum 3538/3541" in coverage_row["Evidence"]


def test_project_status_stage_map_reports_completed_public_ux_review():
    rows = project_status._remaining_public_stage_rows(
        {
            "tickers_total": 3541,
            "tickers_with_prices": 3541,
            "tickers_price_ready": 3540,
            "tickers_usable_for_momentum": 3538,
            "tickers_fundamentals_ready": 2810,
            "tickers_dcf_ready": 2693,
            "tickers_peer_ready": 29,
            "data_gaps": 207,
            "data_sources_optional_locked": 3,
        },
        source_operator_summary={"needs_setup": ["fmp"]},
        trusted_data_pilot_has_candidates=False,
        price_coverage_complete=True,
        git_status_line="## main...origin/main",
        public_ux_review_status={
            "share_review_gate": "share_review_ready",
            "status": "review_complete",
            "pending_rows": 0,
            "classification_counts": {"resolved": 9, "resolved_post_fix": 1},
            "next_safe_command": "make public-ux-review-notes-check",
        },
    )

    ux_row = next(row for row in rows if row["Stage"] == "Public UX polish")
    assert ux_row["State"] == "share_review_ready"
    assert "10/10 public desktop/mobile review rows resolved" in ux_row["Evidence"]
    assert "Rerun make public-ux-review-notes-check after UI copy, layout, or route changes" in ux_row["Next Action"]


def test_project_status_fast_check_pivots_from_reviewed_non_actionable_peers(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "AACB", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": False},
            {"ticker": "NVDA", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": True},
        ]
    ).to_csv(tmp_path / "data" / "reports" / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "priority": 3,
                "ticker": "AACB",
                "dataset": "peers",
                "status": "missing_or_incomplete",
                "reason": "No local peer mapping is configured for this ticker.",
                "recommended_action": "Run make focus-peers TICKER=AACB first.",
                "focus_command": "make focus-peers TICKER=AACB",
                "example_command": "make templates",
            },
        ]
    ).to_csv(tmp_path / "outputs" / "data_onboarding_actions.csv", index=False)
    pd.DataFrame(
        [
            {
                "Step": "Fix top peers blocker (AACB)",
                "Command": "make focus-peers TICKER=AACB",
                "Reason": "No local peer mapping is configured for this ticker.",
                "SourceContext": "data/imports/peers.csv",
                "FreshnessContext": "manual_input_needed",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)
    (tmp_path / "data" / "reviewed_batch_proofs.csv").write_text(
        "batch_id,lane,tickers,final_outcome,changed_tickers,notes\n"
        "RB-PEER-AACB,peers,AACB,still_blocked,none,"
        "\"AACB peer source review already found no source-backed mapping rows.\"\n",
        encoding="utf-8",
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert commands[0] == "make trusted-data-pilot-candidates TOP_N=10"
    assert "make focus-peers TICKER=AACB" not in commands
    assert payload["top_onboarding_actions"] == []


def test_project_status_fast_check_pivots_from_reviewed_non_actionable_dotted_peer_ticker(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "BF.B", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": False},
            {"ticker": "NVDA", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": True},
        ]
    ).to_csv(tmp_path / "data" / "reports" / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "priority": 3,
                "ticker": "BF.B",
                "dataset": "peers",
                "status": "missing_or_incomplete",
                "reason": "No local peer mapping is configured for this ticker.",
                "recommended_action": "Run make focus-peers TICKER=BF.B first.",
                "focus_command": "make focus-peers TICKER=BF.B",
                "example_command": "make templates",
            },
        ]
    ).to_csv(tmp_path / "outputs" / "data_onboarding_actions.csv", index=False)
    pd.DataFrame(
        [
            {
                "Step": "Fix top peers blocker (BF.B)",
                "Command": "make focus-peers TICKER=BF.B",
                "Reason": "No local peer mapping is configured for this ticker.",
                "SourceContext": "data/imports/peers.csv",
                "FreshnessContext": "manual_input_needed",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)
    (tmp_path / "data" / "reviewed_batch_proofs.csv").write_text(
        "batch_id,lane,tickers,final_outcome,changed_tickers,notes\n"
        "RB-PEER-BFB,peers,BF.B,still_blocked,none,"
        "\"BF.B peer source review already found no source-backed mapping rows.\"\n",
        encoding="utf-8",
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert commands[0] == "make trusted-data-pilot-candidates TOP_N=10"
    assert "make focus-peers TICKER=BF.B" not in commands
    assert payload["top_onboarding_actions"] == []


def test_project_status_fast_check_pivots_from_ledger_covered_optional_context(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": True},
            {"ticker": "AMD", "price_ready": True, "momentum_ready": True, "dcf_ready": True, "peer_ready": True},
        ]
    ).to_csv(tmp_path / "data" / "reports" / "ticker_readiness_report.csv", index=False)
    pd.DataFrame(
        [
            {
                "priority": 4,
                "ticker": "NVDA",
                "dataset": "earnings",
                "status": "missing_optional_context",
                "reason": "No local earnings row is configured.",
                "recommended_action": "Use make templates only if a trusted source row exists.",
                "focus_command": "make templates",
                "example_command": "make templates",
            },
        ]
    ).to_csv(tmp_path / "outputs" / "data_onboarding_actions.csv", index=False)
    pd.DataFrame(
        [
            {
                "Step": "Fix top earnings blocker (NVDA)",
                "Command": "make templates",
                "Reason": "No local earnings row is configured.",
                "SourceContext": "data/imports/earnings.csv",
                "FreshnessContext": "optional_missing",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "project_status_next_steps.csv", index=False)
    (tmp_path / "data" / "reviewed_batch_proofs.csv").write_text(
        "batch_id,lane,tickers,final_outcome,changed_tickers,notes\n"
        "RB-OPT-NVDA,optional_context,NVDA,still_blocked,none,"
        "\"No trusted optional earnings or estimates row exists.\"\n"
        "RB-OPT-AMD,optional_context,AMD,still_blocked,none,"
        "\"No trusted optional earnings or estimates row exists.\"\n",
        encoding="utf-8",
    )

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    commands = [row["Command"] for row in payload["recommended_next_command_rows"]]
    assert "make templates" not in commands
    assert commands[0] == "make trusted-data-pilot-candidates TOP_N=10"
    assert payload["top_onboarding_actions"] == []


def test_project_status_fast_check_respects_ticker_filter(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5, tickers=["nvda"])

    assert payload is not None
    assert payload["summary"]["tickers_total"] == 1
    assert payload["summary"]["tickers_with_prices"] == 1
    assert payload["summary"]["onboarding_actions"] == 0
    assert payload["top_onboarding_actions"] == []


def test_project_status_fast_check_distinguishes_price_rows_from_price_ready(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "price_rows": 20, "price_ready": True},
            {"ticker": "AMD", "price_rows": 1, "price_ready": False},
        ]
    ).to_csv(tmp_path / "data" / "price_coverage_report.csv", index=False)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    assert payload["summary"]["tickers_with_prices"] == 2
    assert payload["summary_count_origins"]["tickers_with_prices"] == "price_coverage_report"
    coverage_stage = next(row for row in payload["remaining_public_stage_rows"] if row["Stage"] == "Coverage depth")
    assert coverage_stage["State"] == "ready_with_known_gaps"
    assert "Saved readiness: price 1/2" in coverage_stage["Evidence"]
    project_status._print_human(payload)
    output = capsys.readouterr().out
    assert "Saved price-ready tickers: 1/2" in output
    assert "Working-universe planning coverage: unavailable" in output
    assert "Ready now: 2 with price rows" not in output


def test_project_status_fast_check_warns_when_source_csv_is_newer(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    readiness_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    source_path = tmp_path / "data" / "peers.csv"
    source_path.write_text("ticker,peer_ticker,source\nNVDA,AMD,fixture\n", encoding="utf-8")
    old_time = 1_700_000_000
    new_time = old_time + 60
    os.utime(readiness_path, (old_time, old_time))
    os.utime(source_path, (new_time, new_time))

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    assert payload["warnings"]
    assert "make readiness" in payload["warnings"][0]
    assert "data/peers.csv" in payload["warnings"][0]


def test_project_status_fast_check_ignores_clean_git_mtime_after_restore(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    readiness_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    source_path = tmp_path / "data" / "peers.csv"
    source_path.write_text("ticker,peer_ticker,source\nNVDA,AMD,fixture\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=tmp_path, check=True, capture_output=True, text=True)
    old_time = 1_700_000_000
    new_time = old_time + 60
    os.utime(readiness_path, (old_time, old_time))
    os.utime(source_path, (new_time, new_time))

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    assert payload["warnings"] == []


def test_project_status_fast_check_warns_when_git_source_content_changes(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    readiness_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    source_path = tmp_path / "data" / "peers.csv"
    source_path.write_text("ticker,peer_ticker,source\nNVDA,AMD,fixture\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=tmp_path, check=True, capture_output=True, text=True)
    source_path.write_text("ticker,peer_ticker,source\nNVDA,AMD,updated fixture\n", encoding="utf-8")
    old_time = 1_700_000_000
    new_time = old_time + 60
    os.utime(readiness_path, (old_time, old_time))
    os.utime(source_path, (new_time, new_time))

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)

    assert payload is not None
    assert payload["warnings"]
    assert "data/peers.csv" in payload["warnings"][0]


def test_project_status_cli_check_labels_stale_generated_snapshot_before_counts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    readiness_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    source_path = tmp_path / "data" / "fundamentals.csv"
    source_path.write_text("ticker,revenue,source\nMETA,1,fixture\n", encoding="utf-8")
    old_time = 1_700_000_000
    new_time = old_time + 60
    os.utime(readiness_path, (old_time, old_time))
    os.utime(source_path, (new_time, new_time))

    argv_before = sys.argv[:]
    sys.argv = ["python", "--project-root", str(tmp_path), "--check", "--top-n", "2"]
    try:
        main()
        output = capsys.readouterr().out
    finally:
        sys.argv = argv_before

    freshness_index = output.index("Snapshot freshness: generated snapshot may be stale")
    warning_index = output.index("Warning: Generated status artifacts may be stale")
    summary_index = output.index("Project status summary (stale generated snapshot):")
    ready_index = output.index(
        "Ready in saved snapshot: 1/2 price-ready, 1/2 fundamentals/input-ready, 1/2 operating-company DCF-ready, 0/2 peer-ready."
    )

    assert freshness_index < warning_index < summary_index < ready_index
    assert "Ready now: 1 price-ready" not in output
    assert "generated report" not in output.lower()
    assert "Inspection needed: run make readiness-preview TOP_N=20 before using exact saved counts." in output
    assert "does not refresh or persist saved readiness" in output


def test_project_status_human_write_output_reports_written_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    _write_minimal_local_data(tmp_path)

    argv_before = sys.argv[:]
    sys.argv = ["python", "--project-root", str(tmp_path), "--write-output", "--top-n", "2"]
    try:
        main()
        output = capsys.readouterr().out.lower()
    finally:
        sys.argv = argv_before

    assert "wrote:" in output
    assert "project_status.json" in output
    assert "project_status_summary.csv" in output


def test_project_status_refresh_artifacts_writes_supporting_operator_outputs(tmp_path: Path):
    _write_minimal_local_data(tmp_path)
    pd.DataFrame(
        [
            {
                "run_timestamp": "2026-05-21T00:00:00+00:00",
                "ticker": "AMD",
                "requested_start": "",
                "requested_end": "2026-05-21",
                "provider": "FakePriceSource",
                "status": "parse_error",
                "rows_fetched": 0,
                "rows_merged": 0,
                "error_category": "parse_error",
                "error_message": "AMD: parse failed",
                "fallback_used": True,
                "recommended_action": "Retry later or use the manual price import draft workflow in data/imports/prices.csv.",
            }
        ]
    ).to_csv(tmp_path / "outputs" / "price_update_status.csv", index=False)

    payload = write_project_status_output(tmp_path, top_n=2, refresh_supporting_outputs=True)
    outputs_dir = tmp_path / "outputs"

    assert (outputs_dir / "data_source_status.csv").exists()
    assert (outputs_dir / "data_gap_report.csv").exists()
    assert (outputs_dir / "ticker_data_coverage.csv").exists()
    assert (outputs_dir / "data_onboarding_actions.csv").exists()
    assert (outputs_dir / "data_quality_wizard.csv").exists()
    assert (outputs_dir / "liquidity_risk.csv").exists()
    assert (outputs_dir / "correlation_risk.csv").exists()
    assert (outputs_dir / "research_action_queue.csv").exists()
    assert (outputs_dir / "project_status.json").exists()
    refreshed_price_status = pd.read_csv(outputs_dir / "price_update_status.csv")
    assert refreshed_price_status.iloc[0]["focus_command"] == "make focus-price TICKER=AMD"
    assert refreshed_price_status.iloc[0]["target_file"] == "data/imports/prices.csv"
    assert payload["recommended_next_command_rows"][0]["Command"] == "make focus-price TICKER=NVDA"


def test_project_status_refresh_reuses_current_research_health_outputs(tmp_path: Path, monkeypatch):
    _write_minimal_local_data(tmp_path)
    output_dir = tmp_path / "outputs"
    for filename in ["data_quality_wizard.csv", "liquidity_risk.csv", "correlation_risk.csv"]:
        (output_dir / filename).write_text("Ticker,Reason\nNVDA,current\n", encoding="utf-8")
        os.utime(output_dir / filename, (300, 300))
    for path in (tmp_path / "data").glob("*.csv"):
        os.utime(path, (200, 200))

    def fail_research_health(*_args, **_kwargs):
        raise AssertionError("current research-health outputs should be reused during status refresh")

    monkeypatch.setattr(project_status, "run_research_health", fail_research_health)

    payload = write_project_status_output(tmp_path, top_n=2, refresh_supporting_outputs=True)

    assert payload["summary"]["tickers_total"] == 1
    assert (output_dir / "research_action_queue.csv").exists()


def test_project_status_refresh_reuses_fresh_onboarding_payload(tmp_path: Path, monkeypatch):
    _write_minimal_local_data(tmp_path)
    output_dir = tmp_path / "outputs"
    for filename in ["data_quality_wizard.csv", "liquidity_risk.csv", "correlation_risk.csv"]:
        (output_dir / filename).write_text("Ticker,Reason\nNVDA,current\n", encoding="utf-8")
        os.utime(output_dir / filename, (300, 300))
    for path in (tmp_path / "data").glob("*.csv"):
        os.utime(path, (200, 200))
    original_write_onboarding_outputs = project_status.write_onboarding_outputs
    original_build_onboarding_payload = project_status.build_onboarding_payload

    def write_then_block_recompute(*args, **kwargs):
        payload = original_write_onboarding_outputs(*args, **kwargs)

        def fail_full_recompute(*_args, **_kwargs):
            raise AssertionError("status refresh should reuse the onboarding payload it just wrote")

        monkeypatch.setattr(project_status, "build_onboarding_payload", fail_full_recompute)
        return payload

    monkeypatch.setattr(project_status, "write_onboarding_outputs", write_then_block_recompute)

    payload = write_project_status_output(tmp_path, top_n=2, refresh_supporting_outputs=True)

    assert payload["summary"]["tickers_total"] == 1
    monkeypatch.setattr(project_status, "build_onboarding_payload", original_build_onboarding_payload)


def test_project_status_refresh_rebuilds_stale_research_health_outputs(tmp_path: Path, monkeypatch):
    _write_minimal_local_data(tmp_path)
    output_dir = tmp_path / "outputs"
    for filename in ["data_quality_wizard.csv", "liquidity_risk.csv", "correlation_risk.csv"]:
        (output_dir / filename).write_text("Ticker,Reason\nNVDA,stale\n", encoding="utf-8")
        os.utime(output_dir / filename, (100, 100))
    for path in (tmp_path / "data").glob("*.csv"):
        os.utime(path, (200, 200))
    calls: list[bool] = []

    def fake_research_health(_root, *, data_dir=None, output_dir=None, write_output=False):
        calls.append(write_output)
        target = Path(output_dir)
        for filename in ["data_quality_wizard.csv", "liquidity_risk.csv", "correlation_risk.csv"]:
            (target / filename).write_text("Ticker,Reason\nNVDA,rebuild\n", encoding="utf-8")
        return {"files": {}, "row_counts": {}, "warnings": []}

    monkeypatch.setattr(project_status, "run_research_health", fake_research_health)

    payload = write_project_status_output(tmp_path, top_n=2, refresh_supporting_outputs=True)

    assert calls == [True]
    assert payload["summary"]["tickers_total"] == 1


def test_project_status_human_refresh_artifacts_keeps_cli_clean_and_readiness_fail_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    _write_minimal_local_data(tmp_path)

    argv_before = sys.argv[:]
    sys.argv = ["python", "--project-root", str(tmp_path), "--refresh-artifacts", "--top-n", "2"]
    try:
        main()
        output = capsys.readouterr().out.lower()
    finally:
        sys.argv = argv_before

    assert "project status summary" in output
    assert "readiness built: unavailable" in output
    assert "wrote:" not in output
    assert (tmp_path / "outputs" / "project_status.json").exists()
    assert not (tmp_path / "data/reports/ticker_readiness_report.csv").exists()
    assert not (tmp_path / "data/dcf_readiness.csv").exists()
    assert not (tmp_path / "data/earnings_readiness.csv").exists()
    assert not (tmp_path / "data/analyst_estimates_readiness.csv").exists()
    assert not (tmp_path / "outputs/local/derived").exists()


def test_project_status_prefers_bundle_matching_top_blocker_ticker(tmp_path: Path):
    data_dir = tmp_path / "data"
    outputs_dir = tmp_path / "outputs"
    data_dir.mkdir()
    outputs_dir.mkdir()
    pd.DataFrame(
        [
            {
                "ticker": "NVDA",
                "date": f"2026-01-{day:02d}",
                "open": 10 + day,
                "high": 11 + day,
                "low": 9 + day,
                "close": 10 + day,
                "volume": 1000 + day,
            }
            for day in range(1, 23)
        ]
    ).to_csv(data_dir / "prices.csv", index=False)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"},
            {"ticker": "AMD", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"},
        ]
    ).to_csv(data_dir / "universe.csv", index=False)
    pd.DataFrame([{"ticker": "NVDA", "shares": 1, "primarypurpose": "Momentum Leader"}]).to_csv(
        data_dir / "holdings.csv",
        index=False,
    )
    pd.DataFrame([{"ticker": "NVDA", "theme": "AI"}]).to_csv(data_dir / "fundamentals.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=5)

    assert payload["top_onboarding_actions"][0]["ticker"] == "AMD"
    assert payload["recommended_next_command_rows"][0]["Step"] == "Preview next capped missing-price batch"
    assert payload["recommended_next_command_rows"][0]["Command"] == "make price-refresh-loop DRY_RUN=1"
    assert (
        payload["recommended_next_command_rows"][0]["FreshnessContext"]
        == "dry-run first; verify source readiness notes and local CSV changes after any refresh"
    )
    assert "generated CSV churn" not in payload["recommended_next_command_rows"][0]["FreshnessContext"]
    assert payload["recommended_next_command_rows"][1]["Step"] == "Rank trusted data pilot candidates"
    assert payload["recommended_next_command_rows"][1]["Command"] == "make trusted-data-pilot-candidates TOP_N=10"
    assert payload["recommended_next_command_rows"][2]["Step"] == "Fix top prices blocker (AMD)"
    assert payload["recommended_next_command_rows"][3]["Step"] == "Open Price Coverage Guided Data Batch (Broader Queue)"
    assert payload["recommended_next_command_rows"][3]["Command"] == "make runbook-prices-broader"
    assert payload["recommended_next_command_rows"][3]["FreshnessContext"] == "guided batch generated from current onboarding outputs"


def test_project_status_prefers_holdings_first_price_blockers_when_priority_matches(tmp_path: Path):
    data_dir = tmp_path / "data"
    outputs_dir = tmp_path / "outputs"
    data_dir.mkdir()
    outputs_dir.mkdir()
    pd.DataFrame(
        [
            {"ticker": "NVDA", "date": "2026-01-01", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1000},
            {"ticker": "NVDA", "date": "2026-01-02", "open": 10, "high": 12, "low": 9, "close": 11, "volume": 1100},
        ]
    ).to_csv(data_dir / "prices.csv", index=False)
    pd.DataFrame(
        [
            {"ticker": "META", "theme": "AI", "sectoretf": "QQQ", "defaultpurpose": "Core Compounder"},
            {"ticker": "AMD", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"},
            {"ticker": "NVDA", "theme": "AI", "sectoretf": "SMH", "defaultpurpose": "Momentum Leader"},
        ]
    ).to_csv(data_dir / "universe.csv", index=False)
    pd.DataFrame(
        [
            {"ticker": "NVDA", "shares": 1, "primarypurpose": "Momentum Leader"},
            {"ticker": "META", "shares": 1, "primarypurpose": "Core Compounder"},
        ]
    ).to_csv(data_dir / "holdings.csv", index=False)
    pd.DataFrame([{"ticker": "NVDA", "theme": "AI"}]).to_csv(data_dir / "fundamentals.csv", index=False)

    payload = build_project_status_payload(tmp_path, top_n=5)

    assert payload["top_onboarding_actions"][0]["ticker"] == "META"
    assert payload["top_onboarding_actions"][0]["focus_command"] == "make focus-price TICKER=META"
    assert payload["recommended_next_command_rows"][0]["Command"] == "make focus-price TICKER=META"
    assert payload["recommended_next_command_rows"][1]["Step"] == "Rank trusted data pilot candidates"
    assert payload["recommended_next_command_rows"][1]["Command"] == "make trusted-data-pilot-candidates TOP_N=10"
    assert payload["recommended_next_command_rows"][2]["Step"] == "Open Price Coverage Guided Data Batch"
    assert payload["recommended_next_command_rows"][2]["Command"] == "make runbook-prices"


def test_project_status_stale_gate_suppresses_broad_next_steps(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=5)
    assert payload is not None
    gate = ContinuationGate(
        state="inspection_only",
        next_safe_command="make readiness-preview TOP_N=20",
        reason="Selected-profile source dates are newer than saved readiness.",
        rebuild_command="make readiness",
        stop_rule="Do not start broad refresh, source-proof, apply, or readiness-rebuild work.",
        suppress_execution=True,
    )

    project_status._print_human(payload, continuation_gate=gate)
    output = capsys.readouterr().out

    assert "Continuation gate: inspection_only" in output
    assert "Continuation-safe next action: make readiness-preview TOP_N=20" in output
    assert "Rebuild boundary: make readiness requires an intentional reviewed write." in output
    assert "Top locked inputs to review:" not in output
    assert "make price-refresh-loop DRY_RUN=1" not in output
    assert "make trusted-data-pilot-candidates TOP_N=10" not in output


def test_project_status_human_keeps_saved_readiness_out_of_working_denominator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=2)
    assert payload is not None
    payload["summary"]["tickers_total"] = 4
    payload["coverage_populations"]["working_universe"] = {
        "status": "available", "total": 4, "has_prices": 2, "momentum_usable": 2,
    }
    payload["remaining_public_stage_rows"] = [
        {"Stage": "Coverage depth", "State": "price_gap_remaining", "Evidence": "fundamentals 1/4; DCF 1/4"},
        {"Stage": "Peer readiness upgrade", "State": "awaiting_reviewed_source", "Evidence": "0/4 peer-ready"},
    ]
    gate = ContinuationGate(
        state="inspection_only", next_safe_command="make readiness-preview TOP_N=20",
        reason="Saved readiness is stale.", rebuild_command="", stop_rule="No broad refresh.",
        suppress_execution=True,
    )

    project_status._print_human(
        payload, continuation_gate=gate,
        saved_coverage=CoverageCounts(total=2, price_ready=1, fundamentals_ready=1, dcf_ready=1, peer_ready=0),
    )
    output = capsys.readouterr().out

    assert "Working-universe planning rows: 4" in output
    assert "Saved fundamentals/input-ready tickers: 1/2" in output
    assert "Saved operating-company DCF-ready tickers: 1/2" in output
    assert "Saved peer-ready tickers: 0/2" in output
    assert "fundamentals 1/4" not in output
    assert "DCF 1/4" not in output
    assert "0/4 peer-ready" not in output


def test_fast_status_exposes_saved_coverage_without_inventing_working_coverage(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=2)

    assert payload is not None
    assert payload["coverage_populations"]["saved_readiness"] == {
        "status": "available",
        "total": 2,
        "price_ready": 1,
        "momentum_ready": 1,
        "fundamentals_ready": 1,
        "dcf_ready": 1,
        "peer_ready": 0,
        "source": "data/reports/ticker_readiness_report.csv",
        "profile_key": "default",
        "data_dir": str(tmp_path / "data"),
    }
    assert payload["coverage_populations"]["working_universe"]["status"] == "unavailable"
    assert payload["coverage_populations"]["working_universe"]["total"] is None
    assert "0/2 peer-ready" in str(payload["remaining_public_stage_rows"])
    assert "Working-universe planning coverage unavailable" in str(payload["remaining_public_stage_rows"])


def test_fast_status_marks_legacy_count_unverified_when_saved_flag_is_missing(tmp_path: Path):
    _write_fast_status_artifacts(tmp_path)
    report_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    frame = pd.read_csv(report_path, dtype=str)
    frame.loc[0, "price_ready"] = ""
    frame.to_csv(report_path, index=False)

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=2)

    assert payload is not None
    assert payload["coverage_populations"]["saved_readiness"]["price_ready"] is None
    assert payload["summary_count_origins"]["tickers_price_ready"] == "saved_readiness_unverified"
    assert payload["summary_coverage_authority"] == "coverage_populations"


def test_working_population_does_not_count_false_text_as_true():
    population = project_status._working_universe_population(
        [
            {"has_prices": "False", "usable_for_momentum": "False"},
            {"has_prices": "True", "usable_for_momentum": "yes"},
        ]
    )

    assert population == {
        "status": "available", "total": 2, "has_prices": 1, "momentum_usable": 1,
    }


def test_saved_population_uses_profile_readiness_truth_values(tmp_path: Path):
    report_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    report_path.parent.mkdir(parents=True)
    pd.DataFrame([{
        "ticker": "NVDA", "price_ready": "ready", "momentum_ready": "y",
        "fundamentals_ready": "yes", "dcf_ready": "1", "peer_ready": "False",
    }]).to_csv(report_path, index=False)

    population = project_status._saved_readiness_population(tmp_path, tmp_path / "data")

    assert population["price_ready"] == 1
    assert population["momentum_ready"] == 1
    assert population["fundamentals_ready"] == 1
    assert population["dcf_ready"] == 1
    assert population["peer_ready"] == 0


def test_saved_population_truncated_row_withholds_unknown_flags(tmp_path: Path):
    report_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    report_path.parent.mkdir(parents=True)
    report_path.write_text(
        "ticker,price_ready,momentum_ready,fundamentals_ready,dcf_ready,peer_ready\nAAA\n",
        encoding="utf-8",
    )

    population = project_status._saved_readiness_population(tmp_path, tmp_path / "data")

    assert population["status"] == "available"
    assert population["total"] == 1
    assert population["price_ready"] is None
    assert population["momentum_ready"] is None
    assert population["fundamentals_ready"] is None
    assert population["dcf_ready"] is None
    assert population["peer_ready"] is None


def test_status_coverage_sections_identify_selected_profile(tmp_path: Path, monkeypatch):
    _write_fast_status_artifacts(tmp_path)
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "default")

    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=2)

    assert payload is not None
    assert payload["profile_key"] == "default"
    for population in payload["coverage_populations"].values():
        assert population["profile_key"] == "default"
        assert population["data_dir"] == str(tmp_path / "data")


def test_status_header_missing_readiness_column_is_unavailable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    report_path = tmp_path / "data" / "reports" / "ticker_readiness_report.csv"
    frame = pd.read_csv(report_path).drop(columns=["price_ready"])
    frame.to_csv(report_path, index=False)

    main(["--check", "--project-root", str(tmp_path), "--top-n", "2"])
    output = capsys.readouterr().out

    assert "Saved readiness coverage: price=unavailable; fundamentals=1/2" in output
    assert "Saved readiness coverage: price=0/2" not in output


def test_population_evidence_does_not_change_stage_decisions():
    rows = [
        {"Stage": "Peer readiness upgrade", "State": "awaiting_reviewed_source", "Diagnostic State": "source_gated", "Next Action": "Review peers", "Evidence": "legacy"},
        {"Stage": "Coverage depth", "State": "ready_with_known_gaps", "Next Action": "Review coverage", "Evidence": "legacy"},
    ]
    populations = {
        "saved_readiness": {
            "status": "available", "total": 2, "price_ready": 1, "momentum_ready": 1,
            "fundamentals_ready": 1, "dcf_ready": 1, "peer_ready": 1,
        },
        "working_universe": {
            "status": "unavailable", "total": None, "has_prices": None, "momentum_usable": None,
        },
    }

    updated = project_status._apply_population_stage_evidence(rows, populations)

    assert [{key: value for key, value in row.items() if key != "Evidence"} for row in updated] == [
        {key: value for key, value in row.items() if key != "Evidence"} for row in rows
    ]
    assert "Saved peer-ready: 1/2" in updated[0]["Evidence"]
    assert "Working-universe planning coverage unavailable" in updated[1]["Evidence"]


def test_population_evidence_withholds_malformed_saved_status_count():
    rows = [{"Stage": "Coverage depth", "State": "price_gap_remaining", "Evidence": "legacy"}]
    populations = {
        "saved_readiness": {"status": "available", "total": 2, "price_ready": 1},
        "working_universe": {"status": "available", "total": "bad", "has_prices": 1, "momentum_usable": 1},
    }

    updated = project_status._apply_population_stage_evidence(rows, populations)

    assert "Working-universe planning: price rows unavailable" in updated[0]["Evidence"]
    assert updated[0]["State"] == "price_gap_remaining"


def test_project_status_human_uses_explicit_cohorts_even_when_totals_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=2)
    assert payload is not None
    payload["coverage_populations"] = {
        "saved_readiness": {
            "status": "available", "total": 2, "price_ready": 1,
            "momentum_ready": 1, "fundamentals_ready": 1,
            "dcf_ready": 1, "peer_ready": 0,
        },
        "working_universe": {
            "status": "available", "total": 2,
            "has_prices": 2, "momentum_usable": 2,
        },
    }

    project_status._print_human(payload)
    output = capsys.readouterr().out

    assert "Saved price-ready tickers: 1/2" in output
    assert "Working-universe price rows: 2/2" in output
    assert "Saved fundamentals/input-ready tickers: 1/2" in output
    assert "Ready in saved snapshot: 1/2 price-ready" in output
    assert "Ready now: 2 with price rows" not in output


def test_project_status_human_does_not_count_missing_readiness_as_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)
    payload = project_status._fast_status_payload_from_outputs(tmp_path, top_n=2)
    assert payload is not None
    payload["summary"]["tickers_total"] = 4
    payload["coverage_populations"]["saved_readiness"] = {
        "status": "unavailable", "total": None, "price_ready": None,
        "momentum_ready": None, "fundamentals_ready": None,
        "dcf_ready": None, "peer_ready": None,
    }

    project_status._print_human(payload, saved_coverage=CoverageCounts())
    output = capsys.readouterr().out

    assert "Saved readiness coverage: unavailable (no verified saved readiness rows)" in output
    assert "0/0" not in output
    assert "Ready in saved snapshot: 1 with price rows" not in output


def test_project_status_json_includes_fail_closed_continuation_gate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    _write_fast_status_artifacts(tmp_path)

    main(
        [
            "--check",
            "--json",
            "--project-root",
            str(tmp_path),
            "--data-dir",
            "data",
            "--output-dir",
            "outputs",
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert payload["continuation_gate"]["state"] == "inspection_required"
    assert payload["continuation_gate"]["next_safe_command"] == "make readiness-preview TOP_N=20"
    assert payload["continuation_gate"]["suppress_execution"] is True


def test_status_separates_saved_peer_trends_from_reviewed_valuation(tmp_path, capsys):
    _write_fast_status_artifacts(tmp_path)
    path = tmp_path / "data/reports/peer_readiness_report.csv"
    rows = [
        dict(ticker="NVDA", peer_count=3, peer_trend_comparison_ready=True,
             peer_valuation_comparison_ready=True, peer_valuation_ready_count=3),
        dict(ticker="AMD", peer_count=3, peer_trend_comparison_ready=True,
             peer_valuation_comparison_ready=True, peer_valuation_ready_count=2,
             peer_valuation_anchor_eligible_count=2, peer_valuation_anchor_blockers=""),
    ]
    pd.DataFrame(rows).to_csv(path, index=False)
    before = path.read_bytes()
    args = ["--project-root", str(tmp_path), "--check"]
    main(args)
    assert "Saved peer comparisons · trend 2/2 · valuation 1/2" in capsys.readouterr().out
    main([*args, "--json", "--tickers", "nvda"])
    result = json.loads(capsys.readouterr().out)["saved_peer_comparisons"]
    assert result == {"status": "available", "total": 1, "trend_ready": 1, "valuation_ready": 0}
    assert path.read_bytes() == before


@pytest.mark.parametrize("csv_text, expected", [
    ("", "trend unavailable · valuation unavailable"),
    ("ticker,peer_trend_comparison_ready\nAAA,true\n", "trend 1/1 · valuation unavailable"),
    ("ticker,peer_trend_comparison_ready\nAAA,true\naaa,true\n", "trend unavailable · valuation unavailable"),
])
def test_status_does_not_replace_missing_or_ambiguous_peer_evidence_with_zero(tmp_path, capsys, csv_text, expected):
    _write_fast_status_artifacts(tmp_path)
    if csv_text:
        (tmp_path / "data/reports/peer_readiness_report.csv").write_text(csv_text, encoding="utf-8")
    main(["--project-root", str(tmp_path), "--check"])
    assert "Saved peer comparisons · " + expected in capsys.readouterr().out


def test_local_check_separates_market_recency_from_saved_readiness(tmp_path, monkeypatch, capsys):
    _write_fast_status_artifacts(tmp_path)
    for folder in ("data", "outputs"):
        (tmp_path / folder).rename(tmp_path / "saved")
        (tmp_path / folder).mkdir()
        (tmp_path / "saved").rename(tmp_path / folder / "local")
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")

    class Clock:
        @staticmethod
        def now(tz):
            assert tz == timezone.utc
            return datetime(2026, 7, 27, tzinfo=tz)

    monkeypatch.setattr(project_status, "datetime", Clock)
    prices = tmp_path / "data/local/prices.csv"
    prices.write_text(
        "date,ticker,close\n2026-07-19,NVDA,5\n2026-07-27,NVDA,inf\n"
        "2026-07-20,AMD,6\n2026-07-27,XXX,7\n"
    )
    (tmp_path / "data/prices.csv").write_text("date,ticker,close\n2026-07-27,NVDA,10\n")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.csv")}
    args = ["--check", "--project-root", str(tmp_path)]
    main(args)
    output = capsys.readouterr().out
    assert "Sources through: 2026-07-27" in output
    assert "Saved price-ready tickers: 1/2" in output
    assert "Price coverage on 2026-07-27 · 1/2 within 7 days · 1 older · 0 unavailable" in output
    assert "Latest usable close on 2026-07-20" in output
    main([*args, "--json", "--tickers", "nvda,XXX"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["price_recency"] == dict(
        status="available", as_of="2026-07-27", policy_days=7,
        total=1, current=0, older=1, unavailable=0, latest_usable_date="2026-07-19",
    )
    assert payload["coverage_populations"]["saved_readiness"]["price_ready"] == 1
    assert {p: p.read_bytes() for p in tmp_path.rglob("*.csv")} == before
    prices.unlink()
    main(args)
    output = capsys.readouterr().out
    assert "0/2 within 7 days · 0 older · 2 unavailable" in output
    assert "Latest usable close on" not in output
    main([*args, "--tickers", "XXX"])
    assert "Price coverage unavailable" in capsys.readouterr().out


def test_default_status_does_not_report_private_price_recency(tmp_path, monkeypatch, capsys):
    _write_fast_status_artifacts(tmp_path)
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "default")
    main(["--check", "--json", "--project-root", str(tmp_path)])
    assert "price_recency" not in json.loads(capsys.readouterr().out)
