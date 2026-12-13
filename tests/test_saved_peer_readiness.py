from pathlib import Path

import pandas as pd
import pytest

from src.dashboard import load_peer_readiness_report, single_stock_readiness_snapshot
from src.proof_readiness_reconciliation import load_proof_readiness_reconciliation
from src.readiness_ops import build_peer_readiness_summary
from src.stock_report import _load_local_context


def _report(root: Path, rows: list[dict]) -> Path:
    file = root / "data/reports/peer_readiness_report.csv"
    file.parent.mkdir(parents=True)
    pd.DataFrame(rows).to_csv(file, index=False)
    return file


def _legacy_row(ticker="AAA"):
    return {
        "ticker": ticker,
        "mapping_status": "mapped",
        "peer_ready": True,
        "peer_count": 3,
        "peer_momentum_ready": True,
        "peer_trend_comparison_ready": True,
        "peer_valuation_ready": True,
        "peer_valuation_comparison_ready": True,
        "peer_dcf_comparison_ready": True,
        "peer_valuation_ready_count": 3,
        "next_peer_action": "Peer trend and valuation comparison are ready.",
    }


def test_legacy_csv_keeps_trend_without_claiming_a_reviewed_valuation(tmp_path):
    path = _report(tmp_path, [_legacy_row()])
    before = path.read_bytes()
    data = tmp_path / "data"
    frame, message = load_peer_readiness_report(data)
    assert message is None
    stock = _load_local_context("AAA", tmp_path / "outputs", data)
    for row in (frame.iloc[0], stock["peer"]):
        assert row["peer_ready"] and row["peer_trend_comparison_ready"]
        assert not row["peer_valuation_ready"]
        assert not row["peer_valuation_comparison_ready"]
        assert not row["peer_dcf_comparison_ready"]
        assert row["peer_valuation_ready_count"] == 0
        assert row["peer_blocker_type"] == "peer_comparability_unreviewed"
        assert "comparability" in row["next_peer_action"]
    summary = build_peer_readiness_summary(tmp_path)
    assert summary.trend_ready == 1
    assert summary.peer_valuation_ready == summary.peer_valuation_comparison_ready == 0
    assert summary.valuation_input_blockers == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize("bad_count", ["", "nan", 0, -1, 1, 2.5, 4, "bad"])
def test_partial_or_contradictory_review_evidence_only_holds_the_affected_row(
    tmp_path, bad_count
):
    reviewed = {
        **_legacy_row(),
        "peer_valuation_ready_count": 2,
        "peer_valuation_anchor_eligible_count": 2,
        "peer_valuation_anchor_blockers": "CCC: peer_role_missing",
    }
    _report(
        tmp_path,
        [
            reviewed,
            {
                **reviewed,
                "ticker": "BBB",
                "peer_valuation_anchor_eligible_count": bad_count,
            },
            {
                **reviewed,
                "ticker": "CCC",
                "peer_valuation_ready": False,
                "peer_valuation_comparison_ready": False,
                "peer_dcf_comparison_ready": False,
                "peer_blocker_type": "peer_fundamentals_missing",
                "peer_valuation_ready_count": 1,
            },
        ],
    )
    frame, _ = load_peer_readiness_report(tmp_path / "data")
    assert frame["peer_valuation_comparison_ready"].tolist() == [True, False, False]
    assert frame["peer_valuation_ready_count"].tolist() == [2, 0, 1]
    assert frame.iloc[2]["peer_blocker_type"] == "peer_fundamentals_missing"
    summary = build_peer_readiness_summary(tmp_path)
    assert summary.trend_ready == 3
    assert summary.peer_valuation_ready == summary.peer_valuation_comparison_ready == 1
    assert summary.valuation_input_blockers == 2


def test_minimum_uses_the_engine_policy_even_when_all_counts_agree(tmp_path):
    def candidate(ticker, count):
        return {
            **_legacy_row(ticker),
            "peer_valuation_ready_count": count,
            "peer_valuation_anchor_eligible_count": count,
            "peer_valuation_anchor_blockers": "",
        }

    _report(tmp_path, [candidate("AAA", 1), candidate("BBB", 2), candidate("CCC", 3)])
    assert build_peer_readiness_summary(tmp_path).peer_valuation_ready == 2
    (tmp_path / "config").mkdir()
    config = tmp_path / "config/readiness.yml"
    config.write_text("peer_ready:\n  min_peers: 3\n")
    assert build_peer_readiness_summary(tmp_path).peer_valuation_ready == 1
    assert not _load_local_context(
        "BBB", tmp_path / "outputs", tmp_path / "data", root=tmp_path
    )["peer"]["peer_valuation_ready"]
    config.write_text("peer_ready:\n  min_peers: invalid\n")
    assert build_peer_readiness_summary(tmp_path).peer_valuation_ready == 0


def test_false_legacy_flags_cannot_leave_a_positive_count_or_ready_message(tmp_path):
    row = {
        **_legacy_row(),
        "peer_valuation_ready": False,
        "peer_valuation_comparison_ready": False,
        "peer_dcf_comparison_ready": False,
    }
    _report(
        tmp_path,
        [
            row,
            {**row, "ticker": "BBB", "peer_valuation_ready_count": 0},
            {
                **row,
                "ticker": "CCC",
                "peer_blocker_type": "peer_fundamentals_missing",
                "next_peer_action": "Import missing fundamentals.",
            },
        ],
    )
    frame, _ = load_peer_readiness_report(tmp_path / "data")
    assert frame["peer_valuation_ready_count"].tolist() == [0, 0, 0]
    assert not frame["next_peer_action"].str.contains("are ready").any()
    assert frame["peer_trend_comparison_ready"].all()
    assert frame.iloc[2]["peer_blocker_type"] == "peer_fundamentals_missing"
    assert frame.iloc[2]["next_peer_action"] == "Import missing fundamentals."


def test_proof_reconciliation_cannot_count_a_legacy_valuation_as_supported(tmp_path):
    path = _report(tmp_path, [_legacy_row()])
    (path.parent / "ticker_readiness_report.csv").write_text(
        "ticker,asset_type,excluded_features,fundamentals_ready,dcf_ready,price_ready,peer_ready\n"
        "AAA,company,,True,True,True,True\n"
    )
    proof = load_proof_readiness_reconciliation(root=tmp_path)
    lanes = {row.lane: row.current_ready for row in proof.rows if row.ticker == "AAA"}
    assert lanes["peer_mapping"] is True
    assert lanes["peer_valuation_inputs"] is False


def test_missing_peer_report_does_not_inherit_trend_as_valuation():
    snapshot = single_stock_readiness_snapshot(
        "AAA", pd.DataFrame([{"ticker": "AAA", "peer_ready": True}])
    )
    assert snapshot["peer_ready"] is True
    assert snapshot["peer_valuation_comparison_ready"] is False


@pytest.mark.parametrize(
    "flag",
    [
        "peer_valuation_comparison_ready",
        "peer_valuation_ready",
        "peer_dcf_comparison_ready",
    ],
)
def test_explicit_valuation_hold_wins_over_broad_readiness_in_reports(flag):
    from copy import deepcopy
    from types import SimpleNamespace

    from src.dashboard import (
        stock_report_function_quality_frame,
        stock_report_peer_relative_comparison_frame,
        stock_report_peer_relative_summary,
        stock_report_valuation_boundary_cards,
    )
    from src.stock_report import (
        build_readiness_only_markdown,
        build_stock_report_markdown,
    )

    broad = dict(
        asset_type="company",
        price_ready=True,
        fundamentals_ready=True,
        dcf_ready=True,
        peer_ready=True,
    )
    peer = dict(
        mapping_status="mapped",
        peer_count=3,
        peer_ready=True,
        peer_trend_comparison_ready=True,
    )
    peer.update(
        peer_valuation_ready=True,
        peer_valuation_comparison_ready=True,
        peer_dcf_comparison_ready=True,
    )
    peer[flag] = "False"
    local = dict(readiness=broad, peer=peer)
    payload = dict(
        ticker="AAA",
        readiness={**broad, **peer},
        valuation_readiness=broad,
        valuation_snapshot={
            "status": "calculated",
            "dcf_result": {"status": "calculated", "fair_value_per_share": 20},
            "relative_valuation": {
                "status": "calculated",
                "peer_count": 3,
                "peer_median_multiples": {"pe": 20},
            },
        },
    )
    original = deepcopy((local, payload))
    quality = stock_report_function_quality_frame(payload)
    status = quality.set_index("Function").loc["Peer comparison", "Current Status"]
    assert "valuation withheld" in status.lower()
    assert stock_report_peer_relative_comparison_frame(payload).empty
    assert stock_report_peer_relative_summary(payload)["peer_status"] == "Withheld"
    cards = stock_report_valuation_boundary_cards(payload)
    assert any("peer trend available" in card["title"].lower() for card in cards)
    full = build_stock_report_markdown(
        SimpleNamespace(ticker="AAA", to_dict=lambda: payload), local
    )
    for report in (full, build_readiness_only_markdown("AAA", local)):
        assert "Standalone DCF review" in report
        assert "peer trend comparison can be reviewed" in report
        assert "Peer context: Available" not in report
        assert "peer inputs are ready, but optional" not in report
        assert "Relative valuation: calculated" not in report
        assert "Valuation comparison ready: not ready" in report
        assert "peer valuation status=ready" not in report
    assert (local, payload) == original


def test_peer_hold_cannot_substitute_for_a_missing_company_readiness_row():
    from src.stock_report import build_readiness_only_markdown

    with pytest.raises(LookupError, match="No readiness row"):
        build_readiness_only_markdown(
            "AAA", {"peer": {"peer_valuation_comparison_ready": False}}
        )


def test_conflicting_valuation_flags_cannot_approve_even_a_sufficient_peer_count(
    tmp_path,
):
    row = {
        **_legacy_row(),
        "peer_valuation_anchor_eligible_count": 3,
        "peer_valuation_anchor_blockers": "",
        "peer_valuation_comparison_ready": False,
    }
    _report(tmp_path, [row])
    frame, _ = load_peer_readiness_report(tmp_path / "data")
    assert not frame.iloc[0]["peer_valuation_ready"]
    assert not frame.iloc[0]["peer_dcf_comparison_ready"]
    assert frame.iloc[0]["peer_trend_comparison_ready"]
