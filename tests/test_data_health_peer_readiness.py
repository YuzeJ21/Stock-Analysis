from __future__ import annotations

import pandas as pd

from src import data_health_peer_readiness as peer_readiness


def test_peer_readiness_product_cards_empty_state_keeps_command_out_of_body():
    cards = peer_readiness.peer_readiness_product_cards(None)
    body = str(cards[0]["body"]).lower()

    assert cards[0]["title"] == "Peer readiness not ready yet"
    assert cards[0]["command"] == "make readiness-preview TOP_N=20"
    assert "does not refresh or persist saved readiness" in body
    assert "inspect peer readiness" in body
    assert "copy-only command" not in body
    assert "make " not in body


def test_peer_readiness_product_cards_surface_specific_peer_blockers():
    peer_frame = pd.DataFrame(
        [
            {
                "ticker": "NVDA",
                "peer_ready": True,
                "peer_trend_comparison_ready": True,
                "peer_valuation_comparison_ready": False,
                "peer_dcf_comparison_ready": False,
                "peer_blocker_type": "peer_valuation_blocked",
                "peer_count": 2,
                "ready_peer_count": 2,
                "next_peer_action": "Import DCF-ready fundamentals for mapped peers: AMD.",
            },
            {
                "ticker": "META",
                "peer_ready": False,
                "peer_trend_comparison_ready": False,
                "peer_valuation_comparison_ready": False,
                "peer_dcf_comparison_ready": False,
                "peer_blocker_type": "missing_peer_mapping",
                "peer_count": 0,
                "ready_peer_count": 0,
                "next_peer_action": "Add at least 2 source-backed peer mappings for META in data/imports/peers.csv.",
            },
        ]
    )
    queue = pd.DataFrame({"ticker": ["META"], "priority": [1]})

    cards = peer_readiness.peer_readiness_product_cards(peer_frame, queue)
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert "1/2 ready" in rendered
    assert "missing peer mapping" in rendered
    assert "make focus-peers ticker=meta" in rendered
    assert "make peer-mapping-queue top_n=25" in rendered
    assert "import-file validation" in rendered
    assert "broker" not in rendered
    assert "order" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_peer_readiness_product_cards_prioritize_peer_unlock_worklist_active_scope():
    peer_frame = pd.DataFrame(
        [
            {
                "ticker": "A",
                "peer_ready": False,
                "peer_trend_comparison_ready": False,
                "peer_valuation_comparison_ready": False,
                "peer_dcf_comparison_ready": False,
                "peer_blocker_type": "missing_peer_mapping",
                "next_peer_action": "Add at least 2 source-backed peer mappings for A in data/imports/peers.csv.",
            },
            {
                "ticker": "COHR",
                "peer_ready": False,
                "peer_trend_comparison_ready": False,
                "peer_valuation_comparison_ready": False,
                "peer_dcf_comparison_ready": False,
                "peer_blocker_type": "missing_peer_mapping",
                "next_peer_action": "Add at least 2 source-backed peer mappings for COHR in data/imports/peers.csv.",
            },
        ]
    )
    worklist = pd.DataFrame(
        [
            {
                "priority": 1,
                "ticker": "A",
                "workflow_scope": "master_universe",
                "next_action_summary": "Broad master-universe peer mapping follow-up.",
            },
            {
                "priority": 1,
                "ticker": "COHR",
                "workflow_scope": "active_universe",
                "next_action_summary": "Add active source-backed peer mappings first.",
            },
        ]
    )

    cards = peer_readiness.peer_readiness_product_cards(peer_frame, pd.DataFrame({"ticker": ["A", "COHR"]}), worklist)
    next_card = next(card for card in cards if card["kicker"] == "NEXT PEER TARGET")
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert next_card["title"] == "COHR"
    assert next_card["command"] == "make focus-peers TICKER=COHR"
    assert "active source-backed peer mappings first" in rendered
    assert "broad master-universe peer mapping follow-up" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_peer_readiness_product_cards_prioritize_active_dcf_workflow_before_broad_priority():
    peer_frame = pd.DataFrame(
        [
            {
                "ticker": "AAPL",
                "peer_ready": False,
                "peer_trend_comparison_ready": True,
                "peer_valuation_comparison_ready": False,
                "peer_dcf_comparison_ready": False,
                "peer_blocker_type": "peer_fundamentals_missing",
                "next_peer_action": "Add broad peer fundamentals.",
            },
            {
                "ticker": "CRDO",
                "peer_ready": False,
                "peer_trend_comparison_ready": True,
                "peer_valuation_comparison_ready": False,
                "peer_dcf_comparison_ready": False,
                "peer_blocker_type": "peer_fundamentals_missing",
                "next_peer_action": "Add active peer fundamentals.",
            },
        ]
    )
    worklist = pd.DataFrame(
        [
            {
                "priority": 1,
                "ticker": "AAPL",
                "workflow_group": "peer_valuation_unlock",
                "workflow_scope": "master_universe",
                "next_action_summary": "Broad master-universe peer fundamentals follow-up.",
            },
            {
                "priority": 2,
                "ticker": "CRDO",
                "workflow_group": "peer_valuation_unlock",
                "workflow_scope": "active_universe",
                "next_action_summary": "Active DCF-ready peer valuation follow-up.",
            },
        ]
    )

    cards = peer_readiness.peer_readiness_product_cards(peer_frame, pd.DataFrame({"ticker": ["AAPL", "CRDO"]}), worklist)
    next_card = next(card for card in cards if card["kicker"] == "NEXT PEER TARGET")
    rendered = " ".join(str(value) for card in cards for value in card.values()).lower()

    assert next_card["title"] == "CRDO"
    assert next_card["command"] == "make focus-peers TICKER=CRDO"
    assert "active dcf-ready peer valuation follow-up" in rendered
    assert "broad master-universe peer fundamentals follow-up" not in rendered
    assert "buy" not in rendered
    assert "sell" not in rendered


def test_review_hold_survives_broad_peer_readiness_and_outdated_worklist():
    frame = pd.DataFrame([
        dict(ticker="QQQ", peer_ready=False, peer_valuation_comparison_ready=False,
             peer_blocker_type="excluded_asset_type", next_peer_action="No peer import is required."),
        dict(ticker="FULL", peer_ready=True, peer_valuation_comparison_ready=True,
             peer_trend_comparison_ready=True, peer_blocker_type="ready"),
        dict(ticker="FICT", peer_ready=True, peer_valuation_comparison_ready=False,
             peer_trend_comparison_ready=True, peer_blocker_type="peer_comparability_unreviewed"),
    ])
    worklist = pd.DataFrame([
        dict(priority=1, ticker=ticker, next_action_summary="Obsolete action.")
        for ticker in ["QQQ", "FULL", "UNKNOWN", "FICT"]
    ])
    for stale in (None, worklist, worklist.iloc[:3]):
        cards = {c["kicker"]: c for c in peer_readiness.peer_readiness_product_cards(frame, None, stale)}
        assert "2/3 ready for trend" in cards["PEER READY"]["title"]
        assert "Valuation comparison ready: 1" in cards["PEER READY"]["body"]
        assert cards["TOP PEER BLOCKER"]["title"] == "peer comparability unreviewed"
        target = cards["NEXT PEER TARGET"]
        assert target["title"] == "FICT" and "comparability" in target["body"]
        assert target["command"] == "make peer-mapping-source-review DRY_RUN=1 TICKERS=FICT"
        assert "Obsolete action" not in target["body"]


def test_excluded_or_resolved_rows_never_become_a_peer_repair():
    frame = pd.DataFrame([
        dict(ticker="QQQ", peer_ready=False, mapping_status="excluded", peer_valuation_comparison_ready=False),
        dict(ticker="FULL", peer_ready=True, mapping_status="mapped", peer_valuation_comparison_ready=True),
    ])
    cards = {c["kicker"]: c for c in peer_readiness.peer_readiness_product_cards(frame, frame, frame)}
    assert cards["NEXT PEER TARGET"]["title"] == "Not available"
    assert "TICKER=" not in cards["NEXT PEER TARGET"]["command"]
    assert cards["TOP PEER BLOCKER"]["body"] == "No peer blockers reported."
    assert cards["PEER QUEUE"]["title"] == "0 queued"


def test_comparability_blocker_wins_over_stale_positive_flags_and_untrusted_ticker_text():
    frame = pd.DataFrame([
        dict(ticker=ticker, peer_ready=True, peer_trend_comparison_ready=True, peer_dcf_comparison_ready=True,
             peer_valuation_comparison_ready=True, peer_blocker_type="peer_comparability_unreviewed")
        for ticker in ["bad value", "FICT.A", "OTHER-B"]
    ])
    cards = {c["kicker"]: c for c in peer_readiness.peer_readiness_product_cards(frame)}
    assert cards["NEXT PEER TARGET"]["title"] == "FICT.A"
    assert cards["TOP PEER BLOCKER"]["command"].endswith("TICKERS=FICT.A,OTHER-B")
    assert "Valuation comparison ready: 0" in cards["PEER READY"]["body"]
    assert "DCF peer comparison ready: 0" in cards["PEER READY"]["body"]


def test_peer_actions_follow_profile_switches_without_reusing_the_first_queue(monkeypatch):
    from src.peer_mapping_source_review import peer_validation_sequence

    frame = pd.DataFrame([dict(ticker="FICT", peer_blocker_type="missing_peer_mapping")])
    for profile in ("local", "demo", "default", "local"):
        monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
        cards = {card["kicker"]: card for card in peer_readiness.peer_readiness_product_cards(frame)}
        prefix = "" if profile == "default" else f"STOCK_RESEARCH_DATA_PROFILE={profile} "
        assert cards["NEXT PEER TARGET"]["command"] == prefix + "make focus-peers TICKER=FICT"
        for label in ("PEER QUEUE", "TOP PEER BLOCKER"):
            assert cards[label]["command"] == prefix + "make peer-mapping-queue TOP_N=25"
        sequence = peer_validation_sequence("FICT")
        assert sequence.startswith(prefix + "make imports-validate IMPORT_TICKERS=FICT IMPORT_FILES=peers.csv")
        assert f"reviewed-batch-compare PROFILE={profile}" in sequence
    for invalid in ("", "bad symbol", "AAA,BBB", "NAN", None):
        assert not peer_validation_sequence(invalid)
