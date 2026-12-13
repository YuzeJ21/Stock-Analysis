from pathlib import Path

import pytest

from src.staged_peer_review import load_staged_peer_review


HEADER = "ticker,peer_ticker,peer_group,source,as_of_date\n"
SAVED = "AAA,BBB,Cloud,https://example.test/old,2025-03-01\n"
NEW = "CCC,BBB,Apps,https://example.test/proposed,2025-05-01\n"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "local")
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("STOCK_RESEARCH_WORKSPACE_CONFIG", raising=False)
    data = tmp_path / "data/local"
    (data / "reports").mkdir(parents=True)
    (data / "imports").mkdir()
    (data / "reports/ticker_readiness_report.csv").write_text(
        "ticker,asset_type\nAAA,company\nBBB,company\nCCC,company\nNA,company\nETF,etf\n"
    )
    (data / "peers.csv").write_text(HEADER + SAVED)
    (data / "imports/peers.csv").write_text(HEADER + SAVED + NEW)
    return data


def _files(root: Path):
    return {p: p.read_bytes() for p in root.rglob("*.csv")}


def test_separate_new_and_changed_evidence_from_unchanged_without_writes(local, tmp_path):
    saved = local / "peers.csv"
    saved.write_text(HEADER + SAVED + "CCC,AAA,Cloud,old document,2025-04-02\n")
    (local / "imports/peers.csv").write_text(
        HEADER + SAVED.replace("AAA,BBB", "aaa, bbb ") + NEW + "CCC,AAA,Cloud,new document,2025-05-03\n"
    )
    original = _files(tmp_path)
    result = load_staged_peer_review(tmp_path)
    assert result.unchanged == 1 and not result.excluded and not result.warning
    assert len(result.rows) == 2
    rows = {r.peer_ticker: r for r in result.rows}
    added = rows["BBB"]
    assert (added.ticker, added.peer_group, added.source, added.as_of_date, added.status) == (
        "CCC", "Apps", "https://example.test/proposed", "2025-05-01", "new"
    )
    assert added.missing_fields == (
        "peer_role", "relationship_rationale", "comparability_basis", "valuation_anchor_eligible"
    )
    changed = rows["AAA"]
    assert (changed.status, changed.source, changed.saved_source, changed.saved_as_of_date) == (
        "changed", "new document", "old document", "2025-04-02"
    )
    assert _files(tmp_path) == original


def test_reject_invalid_and_ambiguous_pairs_on_either_side_and_keep_direction(local, tmp_path):
    (local / "peers.csv").write_text(HEADER + SAVED + SAVED)
    (local / "imports/peers.csv").write_text(
        HEADER + SAVED + NEW + NEW.replace("CCC", "ccc")
        + "AAA,AAA,Apps,bad,2025-01-01\n?,AAA,Apps,bad,2025-01-01\n"
        + "AAA,XYZ,Apps,bad,2025-01-01\nXYZ,BBB,Apps,bad,2025-01-01\n"
        + "AAA,ETF,Apps,bad,2025-01-01\nBBB,AAA,Apps,safe,2025-01-01\n"
    )
    result = load_staged_peer_review(tmp_path)
    assert result.excluded == 8 and result.unchanged == 0
    assert [(r.ticker, r.peer_ticker) for r in result.rows] == [("BBB", "AAA")]


def test_ambiguous_company_identity_and_candidate_context_are_excluded(local, tmp_path):
    roster = local / "reports/ticker_readiness_report.csv"
    roster.write_text(roster.read_text() + "aaa,company\n")
    (local / "imports/peers.csv").write_text(
        HEADER.strip() + ",candidate_state\n" + SAVED.strip() + ",\n" + NEW.strip() + ",suggested\n"
    )
    result = load_staged_peer_review(tmp_path)
    assert result.excluded == 2 and not result.rows


def test_review_gaps_include_placeholder_source_date_and_incompatible_role(local, tmp_path):
    (local / "imports/peers.csv").write_text(
        HEADER.strip() + ",peer_role,relationship_rationale,comparability_basis,valuation_anchor_eligible\n"
        "NA,BBB,Apps,<source>,2099-06-31,negative_peer,shared market,<basis>,yes\n"
        "CCC,AAA,Apps,Annual report,2025-02-01,core_peer,shared market,product mix,yes\n"
    )
    result = load_staged_peer_review(tmp_path)
    rows = {r.ticker: r for r in result.rows}
    assert set(rows["NA"].missing_fields) == {"source", "as_of_date", "comparability_basis", "valuation_anchor_eligible"}
    assert not rows["CCC"].missing_fields and rows["CCC"].status == "new"


@pytest.mark.parametrize("profile,mode,workspace", [
    ("demo", "local", False), ("default", "local", False), ("local", "workspace", False),
    ("local", "local", True), ("local", "", False),
])
def test_local_only(local, tmp_path, monkeypatch, profile, mode, workspace):
    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", profile)
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", mode)
    if workspace:
        monkeypatch.setenv("STOCK_RESEARCH_WORKSPACE_ID", "somebody")
    result = load_staged_peer_review(tmp_path)
    assert not result.rows and not result.warning and not result.unchanged and not result.excluded


@pytest.mark.parametrize("file", ["imports/peers.csv", "peers.csv", "reports/ticker_readiness_report.csv"])
def test_bad_headers_and_cross_profile_links_disclose_no_partial_evidence(local, tmp_path, file):
    target = local / file
    target.write_text("ticker,ticker,peer_ticker\nAAA,PRIVATE,CCC\n")
    result = load_staged_peer_review(tmp_path)
    assert result.warning and not result.rows and "PRIVATE" not in result.warning
    outside = tmp_path / "other.csv"
    outside.write_text(HEADER + NEW)
    target.unlink()
    target.symlink_to(outside)
    result = load_staged_peer_review(tmp_path)
    assert result.warning and not result.rows


def test_absent_stage_has_no_output_and_does_not_create_files(local, tmp_path):
    (local / "imports/peers.csv").unlink()
    original = _files(tmp_path)
    result = load_staged_peer_review(tmp_path)
    assert not result.rows and not result.warning
    assert _files(tmp_path) == original
