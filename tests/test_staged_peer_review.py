from pathlib import Path

import pytest

from src.providers.local_importer import apply_import_merge, preview_import_merge, validate_imports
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


@pytest.mark.parametrize("extra,value,changed", [
    ("", "", False),
    (",sector", ",", False),
    (",industry", ",  ", False),
    (",sector,industry", ",Tech,Software", False),
    (",industry,ignored", ",Software,new", False),
    (",ignored", ",new", False),
    (",sector", ",Services", True),
    (",industry", ",Hardware", True),
])
def test_compare_only_fields_the_import_would_update(local, tmp_path, extra, value, changed):
    (local / "peers.csv").write_text(
        HEADER.rstrip() + ",sector,industry,ignored\n" + SAVED.rstrip() + ",Tech,Software,old\n"
    )
    (local / "imports/peers.csv").write_text(
        HEADER.rstrip() + extra + "\n" + SAVED.rstrip() + value + "\n"
    )
    before = _files(tmp_path)
    review = load_staged_peer_review(tmp_path)
    preview = preview_import_merge(data_dir=local)["preview"][0]
    assert before == _files(tmp_path)
    assert review.unchanged == preview["unchanged_rows"] == int(not changed)
    assert len(review.rows) == preview["updated_rows"] == int(changed)
    if changed:
        assert review.rows[0].status == "changed"
        assert review.rows[0].changed_fields == (extra[1:],)
    result = apply_import_merge(data_dir=local)
    assert result["applied"][0]["updated_rows"] == int(changed)
    assert ",old" in (local / "peers.csv").read_text()
    assert load_staged_peer_review(tmp_path).unchanged == 1


@pytest.mark.parametrize("source", ["NA", "null", "N/A", "<NA>", "none", "nan"])
def test_explicit_nulls_in_staged_sources_leave_existing_evidence_unchanged(local, tmp_path, source):
    (local / "imports/peers.csv").write_text(HEADER + SAVED.replace("https://example.test/old", source))
    result = load_staged_peer_review(tmp_path)
    assert result.unchanged == preview_import_merge(data_dir=local)["preview"][0]["unchanged_rows"] == 1


@pytest.mark.parametrize("marker", ["NA", "null", "<candidate>", "not reviewed", "not_run"])
def test_candidate_markers_cannot_be_promoted_by_any_profile(local, tmp_path, marker):
    for path in (local, local.parent):
        stage = path / "imports/peers.csv"
        stage.parent.mkdir(exist_ok=True)
        stage.write_text(HEADER.rstrip() + ",Candidate State\n" + NEW.rstrip() + "," + marker + "\n")
        before = _files(tmp_path)
        assert validate_imports(data_dir=path)["status"] == "invalid"
        assert apply_import_merge(data_dir=path)["status"] == "refused_invalid_imports"
        assert before == _files(tmp_path)
    result = load_staged_peer_review(tmp_path)
    assert not result.rows and result.excluded == 1
    assert result.exclusion_counts == (("Candidate relationships", 1),)


def test_held_peer_changes_retain_the_importers_reasons(local, tmp_path):
    (local / "peers.csv").write_text(
        HEADER.rstrip() + ",peer_role,relationship_rationale,comparability_basis,valuation_anchor_eligible\n"
        + SAVED.rstrip() + ",core_peer,Shared market,Same buyers,yes\n"
    )
    (local / "imports/peers.csv").write_text(HEADER + SAVED.replace("2025-03", "2025-02"))
    result = load_staged_peer_review(tmp_path)
    held = preview_import_merge(data_dir=local)["preview"][0]["holds"]
    assert result.rows[0].hold_reasons == tuple(held[0]["reasons"])
    assert "older_as_of_date" in result.rows[0].hold_reasons

def test_malformed_saved_date_cannot_crash_or_silently_replace_a_review(local, tmp_path):
    (local / "peers.csv").write_text(HEADER + SAVED.replace("2025-03-01", "bad date"))
    (local / "imports/peers.csv").write_text(HEADER + SAVED)
    before = _files(tmp_path)
    result = load_staged_peer_review(tmp_path)
    assert result.rows[0].hold_reasons == ("invalid_saved_as_of_date",)
    assert preview_import_merge(data_dir=local)["status"] == "invalid"
    assert apply_import_merge(data_dir=local)["status"] == "refused_invalid_imports"
    assert _files(tmp_path) == before

def test_normalized_peer_headers_and_blank_candidate_fields_match_import(local, tmp_path):
    pending = local / "imports/peers.csv"
    pending.write_text(
        "Ticker,Peer Ticker,Peer-Group,source,as of date,candidate_state\n" + SAVED.rstrip() + ",\n"
    )
    review = load_staged_peer_review(tmp_path)
    preview = preview_import_merge(data_dir=local)["preview"][0]
    assert not review.warning and not review.rows
    assert review.unchanged == preview["unchanged_rows"] == 1
    pending.write_text("ticker,peer_ticker,peer group,peer-group\nAAA,BBB,cloud,gaming\n")
    assert load_staged_peer_review(tmp_path).warning
    assert preview_import_merge(data_dir=local)["status"] == "invalid"
