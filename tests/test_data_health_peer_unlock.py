from __future__ import annotations

import pandas as pd

from src import data_health_peer_unlock as peer_unlock


def test_peer_unlock_operator_cards_group_priorities_scope_and_next_input():
    worklist = pd.DataFrame(
        [
            {
                "ticker": "A",
                "priority": 1,
                "workflow_group": "dcf_ready_peer_mapping",
                "workflow_scope": "master_universe",
                "next_action_summary": "Add at least two trusted, source-backed peer rows; fallback sector/industry context is not trusted peer data.",
                "next_input_file": "data/imports/peers.csv",
                "validation_sequence": "make templates -> make imports-validate -> make imports-preview -> make imports-apply",
                "focus_command": "make focus-peers TICKER=A",
            },
            {
                "ticker": "META",
                "priority": 1,
                "workflow_group": "dcf_ready_peer_mapping",
                "workflow_scope": "active_universe",
                "next_action_summary": "Add source-backed peers for active universe DCF workflow.",
                "next_input_file": "data/imports/peers.csv",
                "validation_sequence": "make templates -> make imports-validate -> make imports-preview -> make imports-apply",
                "focus_command": "make focus-peers TICKER=META",
            },
            {
                "ticker": "APLD",
                "priority": 3,
                "workflow_group": "peer_mapping_after_price",
                "workflow_scope": "master_universe",
                "next_action_summary": "Add prices first, then peer mappings.",
                "next_input_file": "data/imports/peers.csv",
                "validation_sequence": "make templates -> make imports-validate",
                "focus_command": "make focus-peers TICKER=APLD",
            },
        ]
    )

    cards = peer_unlock.peer_unlock_operator_cards(worklist)
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert "p1: 2" in rendered
    assert "p3: 1" in rendered
    assert "active universe: 1" in rendered
    assert "master universe: 2" in rendered
    assert "active-universe queue: 1" in rendered
    assert "dcf-ready but peer-blocked: 2" in rendered
    assert "meta" in rendered
    assert "data/imports/peers.csv" in rendered
    assert "schema fields: ticker, peer_ticker, peer_group, sector, industry, peer_role, relationship_rationale, comparability_basis, valuation_anchor_eligible, source, as_of_date" in rendered
    assert "make imports-preview" in rendered
    assert "dcf ready peer mapping" in rendered
    assert "peer trend can use mapped peer price history" in rendered
    assert "peer valuation waits for source-backed peer mappings and peer valuation inputs" in rendered
    assert "broker" not in rendered
    assert "order" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_peer_unlock_operator_cards_keep_etf_rows_in_monitor_context():
    worklist = pd.DataFrame(
        [
            {
                "ticker": "QQQ",
                "priority": 1,
                "workflow_group": "dcf_ready_peer_mapping",
                "workflow_scope": "active_universe",
                "next_action_summary": "Add source-backed peers for QQQ.",
                "next_input_file": "data/imports/peers.csv",
                "validation_sequence": "make templates -> make imports-validate",
                "focus_command": "make focus-peers TICKER=QQQ",
            },
            {
                "ticker": "COHR",
                "priority": 1,
                "workflow_group": "dcf_ready_peer_mapping",
                "workflow_scope": "active_universe",
                "next_action_summary": "Add source-backed peers for COHR.",
                "next_input_file": "data/imports/peers.csv",
                "validation_sequence": "make templates -> make imports-validate -> make imports-preview -> make imports-apply",
                "focus_command": "make focus-peers TICKER=COHR",
            },
        ]
    )
    readiness = pd.DataFrame(
        [
            {"ticker": "QQQ", "asset_type": "etf", "in_active_universe": True},
            {"ticker": "COHR", "asset_type": "company", "in_active_universe": True, "dcf_ready": True, "peer_ready": False},
        ]
    )

    cards = peer_unlock.peer_unlock_operator_cards(worklist, readiness)
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert "cohr" in rendered
    assert "active-universe queue: 2" in rendered
    assert "dcf-ready but peer-blocked: 1" in rendered
    assert "make focus-peers ticker=cohr" in rendered
    assert "monitor proxy context" in rendered
    assert "make stock-report-md ticker=qqq" in rendered
    assert "make focus-peers ticker=qqq" not in rendered
    assert "ticker=<ticker>" not in rendered
    assert "peer valuation remains excluded" in rendered
    assert "broker" not in rendered
    assert "order" not in rendered
    assert "trade" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_peer_unlock_operator_cards_empty_state_uses_readiness_proof_copy():
    cards = peer_unlock.peer_unlock_operator_cards(None)
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert cards[0]["title"] == "Peer unlock queue not ready yet"
    assert "inspect the missing peer unlock queue" in rendered
    assert "refresh the peer unlock queue" not in rendered
    assert "outputs/peer_unlock_worklist.csv" not in rendered
    assert cards[0]["command"] == "make readiness-preview TOP_N=20"


def test_peer_unlock_rebuilds_stale_mapping_commands_in_the_selected_profile(monkeypatch):
    frame = pd.DataFrame([
        dict(ticker="INVALID;NAME", priority=1, workflow_group="dcf_ready_peer_mapping"),
        dict(ticker="FICT-B", priority=2, workflow_group="dcf_ready_peer_mapping"),
    ]).assign(
        next_input_file="data/imports/peers.csv",
        next_action_summary="Add OTHER to data/imports/peers.csv",
        focus_command="make imports-apply IMPORT_TICKERS=OTHER",
        validation_sequence="make imports-apply IMPORT_TICKERS=OTHER",
    )
    for profile in ("local", "demo"):
        monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
        cards = {c["kicker"]: c for c in peer_unlock.peer_unlock_operator_cards(frame)}
        row = cards["NEXT PEER ROW"]
        make = f"STOCK_RESEARCH_DATA_PROFILE={profile} make"
        assert row["title"] == "FICT-B"
        assert row["command"] == f"{make} focus-peers TICKER=FICT-B"
        assert f"data/{profile}/imports/peers.csv" in row["body"]
        for step in ("validate", "preview"):
            assert f"{make} imports-{step} IMPORT_TICKERS=FICT-B IMPORT_FILES=peers.csv" in row["body"]
        assert "OTHER" not in str(cards) and "data/imports" not in str(cards)
        assert "imports-apply" not in str(cards)
        assert all(c["command"].startswith(make) for c in cards.values())
        assert "INVALID;NAME" not in str(peer_unlock.peer_unlock_operator_cards(frame.head(1)))


def test_peer_unlock_preserves_price_follow_through_and_excludes_monitor_proxies(monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    frame = pd.DataFrame([
        dict(ticker="ETF", priority=1, workflow_group="dcf_ready_peer_mapping",
             candidate_context_state="excluded", focus_command="make imports-apply IMPORT_TICKERS=ETF"),
        dict(ticker="MAPPED", priority=2, workflow_group="peer_metric_follow_through",
             peer_blocker_type="peer_price_missing", next_input_file="data/local/imports/prices.csv",
             focus_command="make focus-price TICKER=PEER", validation_sequence="Review missing prices"),
    ])
    cards = {c["kicker"]: c for c in peer_unlock.peer_unlock_operator_cards(frame)}
    assert cards["NEXT PEER ROW"]["command"].endswith("make focus-price TICKER=PEER")
    assert "data/local/imports/prices.csv" in cards["NEXT PEER ROW"]["body"]
    assert "peers.csv" not in str(cards) and "peer_ticker" not in str(cards)
    assert cards["MONITOR PROXIES"]["command"] == "STOCK_RESEARCH_DATA_PROFILE=local make stock-report-md TICKER=ETF"
    assert "imports-apply" not in str(cards)
