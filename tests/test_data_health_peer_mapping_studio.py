from __future__ import annotations

import pandas as pd

from src import data_health_peer_mapping_studio as peer_mapping_studio


def test_peer_mapping_studio_summary_cards_are_actionable():
    peer_readiness = pd.DataFrame(
        [
            {
                "ticker": "A",
                "peer_ready": False,
                "peer_blocker_type": "missing_peer_mapping",
                "peer_trend_comparison_ready": False,
                "peer_valuation_comparison_ready": False,
            },
            {
                "ticker": "META",
                "peer_ready": False,
                "peer_blocker_type": "peer_fundamentals_missing",
                "peer_trend_comparison_ready": True,
                "peer_valuation_comparison_ready": False,
            },
            {
                "ticker": "NVDA",
                "peer_ready": True,
                "peer_blocker_type": "",
                "peer_trend_comparison_ready": True,
                "peer_valuation_comparison_ready": True,
            },
        ]
    )
    readiness = pd.DataFrame(
        [
            {"ticker": "A", "dcf_ready": True, "in_active_universe": False},
            {"ticker": "META", "dcf_ready": True, "in_active_universe": True},
            {"ticker": "NVDA", "dcf_ready": True, "in_active_universe": True},
        ]
    )

    cards = peer_mapping_studio.peer_mapping_studio_summary_cards(peer_readiness, readiness)
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert "dcf peer blockers" in rendered
    assert "2 tickers" in rendered
    assert "missing mappings" in rendered
    assert "active-universe affected: 0" in rendered
    assert "peer fundamentals" in rendered
    assert "valuation blocked" in rendered
    assert "make peer-mapping-queue top_n=25" in rendered
    assert "make templates" in rendered
    assert "make imports-validate" in rendered
    assert "broker" not in rendered
    assert "order" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_peer_mapping_studio_summary_cards_empty_state_uses_readiness_proof_copy():
    cards = peer_mapping_studio.peer_mapping_studio_summary_cards(None)
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert cards[0]["title"] == "Peer readiness not ready yet"
    assert "inspect peer readiness" in rendered
    assert "refresh peer readiness proof" not in rendered
    assert "generate peer readiness" not in rendered
    assert cards[0]["command"] == "make readiness-preview TOP_N=20"


def test_studio_counts_held_valuations_separately_from_trends_and_exclusions():
    frame = pd.DataFrame([
        dict(ticker="FICT", peer_ready=True, dcf_ready=True, peer_trend_comparison_ready=True,
             peer_valuation_comparison_ready=False, peer_blocker_type="peer_comparability_unreviewed"),
        dict(ticker="READY", peer_ready=True, dcf_ready=True, peer_trend_comparison_ready=True,
             peer_valuation_comparison_ready=True, peer_blocker_type="ready"),
        dict(ticker="FUND", peer_ready=False, dcf_ready=False, peer_trend_comparison_ready=True,
             peer_valuation_comparison_ready=False, peer_blocker_type="excluded_asset_type"),
    ])
    cards = {c["kicker"]: c for c in peer_mapping_studio.peer_mapping_studio_summary_cards(frame)}
    assert cards["DCF PEER BLOCKERS"]["title"] == "1 ticker"
    assert cards["TREND POSSIBLE"]["title"] == "2 tickers"
    assert cards["ALL PEER-BLOCKED"]["title"] == "1 ticker"
    assert "comparability" in cards["ALL PEER-BLOCKED"]["body"]
    assert cards["ALL PEER-BLOCKED"]["command"] == "make peer-mapping-source-review DRY_RUN=1 TICKERS=FICT"


def test_studio_filters_and_actions_match_comparability_holds_after_narrowing():
    from src.dashboard import build_peer_mapping_studio_frame

    data = pd.DataFrame([
        dict(ticker="HOLD", peer_ready=True, peer_trend_comparison_ready=True, peer_valuation_comparison_ready=False,
             peer_blocker_type="peer_comparability_unreviewed", dcf_ready=True, in_active_universe=True),
        dict(ticker="OUT", peer_ready=True, peer_trend_comparison_ready=True, peer_valuation_comparison_ready=False,
             peer_blocker_type="peer_comparability_unreviewed", dcf_ready=False, in_active_universe=False),
        dict(ticker="DONE", peer_ready=True, peer_trend_comparison_ready=True, peer_valuation_comparison_ready=True,
             peer_blocker_type="ready", dcf_ready=True, in_active_universe=True),
        dict(ticker="FUND", peer_ready=False, peer_trend_comparison_ready=False, peer_valuation_comparison_ready=False,
             peer_blocker_type="excluded_asset_type", dcf_ready=True, in_active_universe=True),
    ])
    worklist = pd.DataFrame([dict(ticker="HOLD", peer_valuation_status="ready",
                                  next_action_summary="Skip review", focus_command="stale")])
    for mode in ("DCF-ready but peer-blocked", "Peer valuation blocked", "All peer-blocked"):
        result = build_peer_mapping_studio_frame(data, peer_unlock_worklist_frame=worklist,
                                                 filter_mode=mode, active_universe_only=True, dcf_ready_only=True)
        assert result.ticker.tolist() == ["HOLD"]
        row = result.iloc[0]
        assert row.focus_command == "make peer-mapping-source-review DRY_RUN=1 TICKERS=HOLD"
        assert row.peer_valuation_status == "peer_comparability_unreviewed"
        assert row.peer_trend_status == "peer_trend_possible"
        assert "comparability" in row.next_action_summary and "Skip review" not in row.next_action
    all_held = build_peer_mapping_studio_frame(data, filter_mode="All peer-blocked")
    assert set(all_held.ticker) == {"HOLD", "OUT"}

def test_studio_distinguishes_all_holds_from_valuation_stage_and_excludes_fund_trends():
    from src.dashboard import build_peer_mapping_studio_frame

    frame = pd.DataFrame([
        dict(ticker="NOPEER", peer_blocker_type="missing_peer_mapping"),
        dict(ticker="REVIEW", peer_blocker_type="peer_comparability_unreviewed", peer_trend_comparison_ready=True),
        dict(ticker="ETF", peer_blocker_type="excluded_asset_type", peer_trend_comparison_ready=True),
    ])
    cards = {c["kicker"]: c for c in peer_mapping_studio.peer_mapping_studio_summary_cards(frame)}
    assert cards["ALL PEER-BLOCKED"]["title"] == "2 tickers"
    assert set(build_peer_mapping_studio_frame(frame, filter_mode="All peer-blocked").ticker) == {"NOPEER", "REVIEW"}
    for mode in ("Peer valuation blocked", "Peer trend comparison ready"):
        assert build_peer_mapping_studio_frame(frame, filter_mode=mode).ticker.tolist() == ["REVIEW"]


def test_local_review_commands_keep_the_selected_profile_in_a_new_shell(monkeypatch):
    from src.dashboard import build_peer_mapping_studio_frame

    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    frame = pd.DataFrame([dict(ticker="FICT", peer_blocker_type="peer_comparability_unreviewed", dcf_ready=True)])
    action = build_peer_mapping_studio_frame(frame).iloc[0]
    assert action.next_input_file == "data/local/imports/peers.csv"
    assert action.focus_command == "STOCK_RESEARCH_DATA_PROFILE=local make peer-mapping-source-review DRY_RUN=1 TICKERS=FICT"
    card = peer_mapping_studio.peer_mapping_studio_summary_cards(frame)[-1]
    assert card["command"] == action.focus_command


def test_studio_rebuilds_missing_mapping_actions_for_the_active_profile(monkeypatch):
    from src.dashboard import build_peer_mapping_studio_frame

    frame = pd.DataFrame([
        dict(ticker="FICT.A", peer_blocker_type="missing_peer_mapping", peer_ready=False, dcf_ready=True),
        dict(ticker="FICT-B", peer_blocker_type="missing_peer_mapping", peer_ready=False, dcf_ready=True),
    ])
    worklist = pd.DataFrame([dict(
        ticker="FICT.A", next_input_file="data/imports/peers.csv", next_action_summary="Edit data/imports/peers.csv",
        validation_sequence="make imports-apply IMPORT_TICKERS=OTHER", focus_command="make focus-peers TICKER=OTHER",
        example_command="make imports-apply IMPORT_TICKERS=OTHER",
    )])
    for profile in ("local", "demo"):
        monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
        prefix = f"STOCK_RESEARCH_DATA_PROFILE={profile} make"
        rows = build_peer_mapping_studio_frame(frame, peer_unlock_worklist_frame=worklist)
        assert len(rows) == 2
        for row in rows.itertuples():
            assert row.next_input_file == f"data/{profile}/imports/peers.csv"
            assert "data/imports" not in row.next_action_summary
            assert row.focus_command == f"{prefix} focus-peers TICKER={row.ticker}"
            assert row.example_command == f"{prefix} peer-mapping-queue TOP_N=25"
            assert "OTHER" not in row.validation_sequence
            for step in ("validate", "preview", "apply"):
                command = next(part for part in row.validation_sequence.split(" -> ") if f"imports-{step}" in part)
                assert command.startswith(f"{prefix} imports-{step} ")
                assert f"IMPORT_TICKERS={row.ticker}" in command.split()
                assert "IMPORT_FILES=peers.csv" in command.split()
        cards = peer_mapping_studio.peer_mapping_studio_summary_cards(frame)
        assert all(card["command"].startswith(prefix) for card in cards if card["kicker"] != "TREND POSSIBLE")
        assert cards[-1]["command"] == f"{prefix} imports-validate IMPORT_FILES=peers.csv"


def test_studio_does_not_suggest_peer_imports_for_excluded_or_invalid_symbols(monkeypatch):
    from src.dashboard import build_peer_mapping_studio_frame

    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    frame = pd.DataFrame([
        dict(ticker="FUND", mapping_status="excluded"),
        dict(ticker="ETF", asset_type="etf"),
        dict(ticker="NOT VALID"),
        dict(ticker="BAD;TOKEN", asset_type="fund"),
        dict(ticker=None),
    ]).assign(peer_blocker_type="missing_peer_mapping", peer_ready=False)
    worklist = frame[["ticker"]].assign(example_command="make imports-apply IMPORT_TICKERS=OTHER")
    rows = build_peer_mapping_studio_frame(frame, peer_unlock_worklist_frame=worklist, filter_mode="Missing peer mapping")
    assert len(rows) == 5
    for row in rows.itertuples():
        if row.ticker in {"ETF", "FUND"}:
            assert row.focus_command == f"STOCK_RESEARCH_DATA_PROFILE=local make stock-report-md TICKER={row.ticker}"
            assert row.next_input_file == f"outputs/local/stock_reports/{row.ticker.lower()}.md"
            assert "imports-" not in row.validation_sequence
        else:
            assert not row.focus_command and not row.validation_sequence and not row.next_input_file
        assert not row.example_command
