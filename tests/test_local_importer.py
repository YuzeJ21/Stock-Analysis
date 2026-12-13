import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from src.paths import DATA_PROFILE_ENV
from src.providers.local_importer import apply_import_merge, preview_import_merge, validate_imports


@pytest.fixture
def private_peer_review(tmp_path):
    folder = tmp_path / "data/local"
    (folder / "imports").mkdir(parents=True)
    header = ("ticker,peer_ticker,peer_group,source,as_of_date,peer_role,relationship_rationale,"
              "comparability_basis,valuation_anchor_eligible\n")
    (folder / "peers.csv").write_text(
        header + "AAA,BBB,cloud,filing-a,2026-05-02,core_peer,Cloud sales,Same subscription base,yes\n"
    )
    return folder, header


@pytest.mark.parametrize("changes,reason", [
    ("ticker,peer_ticker,source,as_of_date\nAAA,BBB,filing-b,2026-05-03\n", "missing_peer_role"),
    ("ticker,peer_ticker,as_of_date,valuation_anchor_eligible\nAAA,BBB,2026-05-03,yes\n", "missing_source"),
    ("ticker,peer_ticker,source,as_of_date\nAAA,BBB,filing-a,2026-04-30\n", "older_as_of_date"),
    ("ticker,peer_ticker,source,as_of_date\nAAA,CCC,filing-x,2099-01-01\n", "future_as_of_date"),
    ("ticker,peer_ticker,valuation_anchor_eligible\nAAA,CCC,yes\n", "missing_peer_role"),
    ("ticker,peer_ticker\nAAA,AAA\n", "self_peer"),
])
def test_private_peer_review_cannot_be_inherited_by_different_evidence(private_peer_review, changes, reason):
    data, _ = private_peer_review
    (data / "imports/peers.csv").write_text(changes)
    original = (data / "peers.csv").read_bytes()
    result = preview_import_merge(data_dir=data)
    item = result["preview"][0]
    assert result["status"] == "invalid" and item["held_rows"] == 1
    assert item["holds"][0]["ticker"] == "AAA"
    assert reason in item["holds"][0]["reasons"]
    assert item["holds"][0]["peer_ticker"] in item["warnings"][-1]
    applied = apply_import_merge(data_dir=data)
    assert applied["status"] == "refused_invalid_imports" and not applied["applied"]
    assert not (data / "backups").exists() and (data / "peers.csv").read_bytes() == original


def test_private_peer_review_replaces_all_review_fields_together(private_peer_review):
    data, header = private_peer_review
    (data / "imports/peers.csv").write_text(
        header + "AAA,BBB,cloud,filing-b,2026-05-03,secondary_peer,Shared market,Different margins,no\n"
    )
    result = apply_import_merge(data_dir=data)
    assert result["status"] == "applied" and result["applied"][0]["updated_rows"] == 1
    row = pd.read_csv(data / "peers.csv").iloc[0]
    assert (row.source, row.valuation_anchor_eligible, row.peer_role) == ("filing-b", "no", "secondary_peer")
    assert preview_import_merge(data_dir=data)["preview"][0]["unchanged_rows"] == 1


def test_private_peer_duplicate_or_candidate_rows_cannot_change_a_review(private_peer_review):
    data, header = private_peer_review
    stage = data / "imports/peers.csv"
    row = "AAA,BBB,cloud,filing-b,2026-05-03,secondary_peer,Shared market,Different margins,yes"
    original = (data / "peers.csv").read_bytes()
    for content in [header + row + "\n" + row + "\n", header.rstrip() + ",candidate_state\n" + row + ",candidate\n"]:
        stage.write_text(content)
        assert apply_import_merge(data_dir=data)["status"] == "refused_invalid_imports"
        assert (data / "peers.csv").read_bytes() == original and not (data / "backups").exists()


@pytest.mark.parametrize("day", ["07/06/2026", "2026-06-01 12:30:00", "not-a-date"])
def test_peer_dates_must_match_the_review_screen(private_peer_review, day):
    data, header = private_peer_review
    (data / "imports/peers.csv").write_text(
        header + f"AAA,BBB,cloud,filing-b,{day},secondary_peer,Shared market,Different margins,no\n"
    )
    assert preview_import_merge(data_dir=data)["status"] == "invalid"


@pytest.fixture(autouse=True)
def _isolate_data_profile(monkeypatch):
    monkeypatch.delenv(DATA_PROFILE_ENV, raising=False)


def _setup_dirs(tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    imports_dir = data_dir / "imports"
    data_dir.mkdir()
    imports_dir.mkdir()
    return data_dir, imports_dir


def test_validate_imports_handles_missing_import_directory(tmp_path: Path):
    result = validate_imports(base_dir=tmp_path)

    assert result["status"] == "no_staged_files"
    assert "Import directory does not exist." in result["warnings"]


@pytest.mark.parametrize(
    ("profile", "data_dir", "import_dir", "target", "expected_peer"),
    [
        ("default", None, None, "data", "BASE"),
        ("local", None, None, "data/local", "LOCAL"),
        ("demo", None, None, "data/demo", "DEMO"),
        ("demo", "data/local", None, "data/local", "LOCAL"),
        ("local", None, "reviewed", "data/local", "CUSTOM"),
        ("default", "data/demo", "reviewed", "data/demo", "CUSTOM"),
    ],
)
def test_peer_imports_use_selected_profile_for_staging_merge_and_backups(
    tmp_path: Path, monkeypatch, profile, data_dir, import_dir, target, expected_peer
):
    monkeypatch.setenv(DATA_PROFILE_ENV, profile)
    header = "ticker,peer_ticker,peer_group\n"
    original = header + "ALFA,EXISTING,original\n"
    profiles = {"data": "BASE", "data/local": "LOCAL", "data/demo": "DEMO"}
    for folder, peer in profiles.items():
        root = tmp_path / folder
        (root / "imports").mkdir(parents=True)
        (root / "peers.csv").write_text(original, encoding="utf-8")
        (root / "imports/peers.csv").write_text(header + f"ALFA,{peer},test\n", encoding="utf-8")
    (tmp_path / "reviewed").mkdir()
    (tmp_path / "reviewed/peers.csv").write_text(header + "ALFA,CUSTOM,test\n", encoding="utf-8")

    options = dict(base_dir=tmp_path, data_dir=data_dir, import_dir=import_dir)
    selected = tmp_path / target
    staged = tmp_path / import_dir if import_dir else selected / "imports"
    validation = validate_imports(**options)
    assert Path(validation["files"][0]["staged_path"]) == staged / "peers.csv"
    assert Path(validation["files"][0]["canonical_path"]) == selected / "peers.csv"
    preview = preview_import_merge(**options)
    assert preview["preview"][0]["new_keys"] == [f"ticker=ALFA, peer_ticker={expected_peer}"]
    assert (selected / "peers.csv").read_text(encoding="utf-8") == original

    applied = apply_import_merge(**options)
    assert applied["status"] == "applied"
    backup = Path(applied["applied"][0]["backup_path"])
    assert backup.is_relative_to(selected / "backups")
    assert backup.read_text(encoding="utf-8") == original
    assert set(pd.read_csv(selected / "peers.csv")["peer_ticker"]) == {"EXISTING", expected_peer}
    for folder in profiles.keys() - {target}:
        assert (tmp_path / folder / "peers.csv").read_text(encoding="utf-8") == original
        assert not (tmp_path / folder / "backups").exists()


def test_missing_local_imports_never_fall_back_to_default_staging(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(DATA_PROFILE_ENV, "local")
    data, imports = _setup_dirs(tmp_path)
    (imports / "peers.csv").write_text("ticker,peer_ticker\nALFA,BASE\n", encoding="utf-8")
    for operation in (validate_imports, preview_import_merge, apply_import_merge):
        result = operation(base_dir=tmp_path)
        assert result["status"] == "no_staged_files"
        assert Path(result["import_dir"]) == data / "local/imports"
    assert not (data / "local").exists()
    assert not (data / "peers.csv").exists()


def test_validate_imports_accepts_valid_staged_fundamentals(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,free_cash_flow,source,as_of_date\n"
        "NVDA,1000,5,200,manual,2026-05-01\n",
        encoding="utf-8",
    )

    result = validate_imports(base_dir=tmp_path)

    assert result["status"] == "valid"
    file_result = result["files"][0]
    assert file_result["dataset_name"] == "fundamentals"
    assert file_result["validation"]["status"] == "valid"
    assert file_result["ticker_count"] == 1


def test_validate_imports_flags_missing_required_ticker_column(tmp_path: Path):
    _data_dir, imports_dir = _setup_dirs(tmp_path)
    (imports_dir / "fundamentals.csv").write_text("revenue,eps\n1000,5\n", encoding="utf-8")

    result = validate_imports(base_dir=tmp_path)

    assert result["status"] == "invalid"
    assert result["files"][0]["validation"]["missing_required_columns"] == ["ticker"]


def test_validate_imports_warns_on_unknown_extra_and_invalid_values(tmp_path: Path):
    _data_dir, imports_dir = _setup_dirs(tmp_path)
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,as_of_date,mystery\n"
        "NVDA,not_numeric,not_a_date,x\n",
        encoding="utf-8",
    )

    result = validate_imports(base_dir=tmp_path)
    warnings = result["files"][0]["validation"]["warnings"]

    assert result["status"] == "valid_with_warnings"
    assert any("numeric" in warning for warning in warnings)
    assert any("dates" in warning for warning in warnings)
    assert any("Unknown columns" in warning for warning in warnings)


def test_preview_import_merge_reports_new_updated_and_unchanged_rows_without_mutation(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    canonical = data_dir / "fundamentals.csv"
    canonical.write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1000,5,old,2026-01-01\n"
        "AAPL,900,4,old,2026-01-01\n",
        encoding="utf-8",
    )
    before = canonical.read_text(encoding="utf-8")
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1100,5.5,new,2026-05-01\n"
        "AAPL,900,4,old,2026-01-01\n"
        "NVDA,1200,6,new,2026-05-01\n",
        encoding="utf-8",
    )

    result = preview_import_merge(base_dir=tmp_path)
    preview = result["preview"][0]

    assert result["status"] == "valid"
    assert preview["updated_rows"] == 1
    assert preview["unchanged_rows"] == 1
    assert preview["new_rows"] == 1
    assert canonical.read_text(encoding="utf-8") == before


def test_preview_import_merge_handles_peers_by_ticker_and_peer_ticker(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "peers.csv").write_text(
        "ticker,peer_ticker,peer_group\n"
        "NVDA,AMD,semis\n",
        encoding="utf-8",
    )
    (imports_dir / "peers.csv").write_text(
        "ticker,peer_ticker,peer_group\n"
        "NVDA,AMD,ai_semis\n"
        "NVDA,AVGO,ai_semis\n",
        encoding="utf-8",
    )

    result = preview_import_merge(base_dir=tmp_path)
    preview = result["preview"][0]

    assert preview["updated_rows"] == 1
    assert preview["new_rows"] == 1


def test_preview_import_merge_handles_peer_candidates_by_ticker_and_peer_ticker(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "peer_candidates.csv").write_text(
        "ticker,peer_ticker,candidate_state,peer_group\n"
        "NVDA,AMD,candidate,semis\n",
        encoding="utf-8",
    )
    (imports_dir / "peer_candidates.csv").write_text(
        "ticker,peer_ticker,candidate_state,peer_group\n"
        "NVDA,AMD,research_only,semis\n"
        "NVDA,AVGO,candidate,semis\n",
        encoding="utf-8",
    )

    result = preview_import_merge(base_dir=tmp_path)
    preview = next(item for item in result["preview"] if item["dataset_name"] == "peer_candidates")

    assert preview["updated_rows"] == 1
    assert preview["new_rows"] == 1


def test_apply_import_merge_creates_backup_and_updates_and_appends_rows(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1000,5,old,2026-01-01\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1100,5.5,new,2026-05-01\n"
        "NVDA,1200,6,new,2026-05-01\n",
        encoding="utf-8",
    )

    result = apply_import_merge(base_dir=tmp_path)

    assert result["status"] == "applied"
    applied = result["applied"][0]
    assert applied["applied"] is True
    assert applied["backup_path"] is not None
    merged = pd.read_csv(data_dir / "fundamentals.csv")
    assert set(merged["ticker"]) == {"MSFT", "NVDA"}
    msft = merged.loc[merged["ticker"] == "MSFT"].iloc[0]
    nvda = merged.loc[merged["ticker"] == "NVDA"].iloc[0]
    assert msft["revenue"] == 1100
    assert msft["source"] == "new"
    assert nvda["as_of_date"] == "2026-05-01"


def test_preview_import_merge_can_filter_to_reviewed_ticker(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1000,5,old,2026-01-01\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1100,5.5,new,2026-05-01\n"
        "BAD,1200,6,new,not_a_date\n",
        encoding="utf-8",
    )

    result = preview_import_merge(base_dir=tmp_path, tickers="MSFT")
    preview = result["preview"][0]

    assert result["status"] == "valid"
    assert result["import_tickers"] == ["MSFT"]
    assert preview["updated_rows"] == 1
    assert preview["new_rows"] == 0
    assert preview["warnings"] == []


def test_apply_import_merge_can_filter_to_reviewed_ticker(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1000,5,old,2026-01-01\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,eps,source,as_of_date\n"
        "MSFT,1100,5.5,new,2026-05-01\n"
        "NVDA,1200,6,new,2026-05-01\n",
        encoding="utf-8",
    )

    result = apply_import_merge(base_dir=tmp_path, tickers=["MSFT"])
    merged = pd.read_csv(data_dir / "fundamentals.csv")

    assert result["status"] == "applied"
    assert result["import_tickers"] == ["MSFT"]
    assert set(merged["ticker"]) == {"MSFT"}
    msft = merged.loc[merged["ticker"] == "MSFT"].iloc[0]
    assert msft["revenue"] == 1100
    assert msft["source"] == "new"


def test_apply_import_merge_can_filter_to_reviewed_file_without_applying_optional_context(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,revenue,shares_outstanding,source,as_of_date\n"
        "AACB,,0,sec_companyfacts,2025-12-31\n",
        encoding="utf-8",
    )
    (data_dir / "earnings.csv").write_text(
        "ticker,next_earnings_date,source\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,shares_outstanding,source,as_of_date\n"
        "AACB,,22175000,sec_filing_document,2026-03-31\n",
        encoding="utf-8",
    )
    (imports_dir / "earnings.csv").write_text(
        "ticker,next_earnings_date,source\n"
        "AACB,1746648000,yfinance_research_api\n",
        encoding="utf-8",
    )

    preview = preview_import_merge(base_dir=tmp_path, tickers="AACB", files=["fundamentals.csv"])
    result = apply_import_merge(base_dir=tmp_path, tickers="AACB", files=["fundamentals.csv"])

    assert [item["file_name"] for item in preview["preview"]] == ["fundamentals.csv"]
    assert [item["file_name"] for item in result["applied"]] == ["fundamentals.csv"]
    fundamentals = pd.read_csv(data_dir / "fundamentals.csv")
    earnings = pd.read_csv(data_dir / "earnings.csv")
    assert fundamentals.loc[0, "shares_outstanding"] == 22175000
    assert earnings.empty


def test_apply_import_merge_preserves_integer_like_sec_cik_text(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,revenue,source,as_of_date,sec_cik\n"
        "MSFT,1000,old,2026-01-01,789019\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,source,as_of_date,sec_cik\n"
        "NVDA,1200,new,2026-05-01,1045810\n",
        encoding="utf-8",
    )

    apply_import_merge(base_dir=tmp_path)
    text = (data_dir / "fundamentals.csv").read_text(encoding="utf-8")

    assert "789019.0" not in text
    assert "1045810.0" not in text
    assert "MSFT,1000,old,2026-01-01,789019" in text
    assert "NVDA,1200,new,2026-05-01,1045810" in text


def test_sparse_staged_import_preserves_existing_canonical_values(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,theme,sector,pe_ratio,revenue,source,as_of_date\n"
        "NVDA,AI Infrastructure,Technology,34,,manual,2026-01-01\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,theme,sector,pe_ratio,revenue,source,as_of_date\n"
        "NVDA,,,,1000,sec_companyfacts,2025-12-31\n",
        encoding="utf-8",
    )

    preview = preview_import_merge(base_dir=tmp_path)
    assert preview["preview"][0]["updated_rows"] == 1

    result = apply_import_merge(base_dir=tmp_path)
    merged = pd.read_csv(data_dir / "fundamentals.csv")
    nvda = merged.loc[merged["ticker"] == "NVDA"].iloc[0]

    assert result["status"] == "applied"
    assert nvda["theme"] == "AI Infrastructure"
    assert nvda["sector"] == "Technology"
    assert nvda["pe_ratio"] == 34
    assert nvda["revenue"] == 1000
    assert nvda["source"] == "sec_companyfacts"
    assert nvda["as_of_date"] == "2025-12-31"


def test_blank_staged_import_is_unchanged_for_existing_canonical_row(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,theme,source,as_of_date\n"
        "NVDA,AI Infrastructure,manual,2026-01-01\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,theme,source,as_of_date\n"
        "NVDA,,,\n",
        encoding="utf-8",
    )

    preview = preview_import_merge(base_dir=tmp_path)

    assert preview["preview"][0]["updated_rows"] == 0
    assert preview["preview"][0]["unchanged_rows"] == 1


def test_optional_context_preview_ignores_timestamp_only_updates(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "earnings.csv").write_text(
        "ticker,next_earnings_date,source,updated_at\n"
        "NVDA,2026-08-26,yfinance_research_api,2026-07-01T08:00:00+00:00\n",
        encoding="utf-8",
    )
    (imports_dir / "earnings.csv").write_text(
        "ticker,next_earnings_date,source,updated_at\n"
        "NVDA,2026-08-26,yfinance_research_api,2026-07-01T09:00:00+00:00\n",
        encoding="utf-8",
    )

    preview = preview_import_merge(base_dir=tmp_path, files=["earnings.csv"])

    assert preview["preview"][0]["updated_rows"] == 0
    assert preview["preview"][0]["unchanged_rows"] == 1


def test_apply_import_merge_preserves_canonical_when_validation_fails(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    canonical = data_dir / "fundamentals.csv"
    canonical.write_text(
        "ticker,revenue\n"
        "MSFT,1000\n",
        encoding="utf-8",
    )
    before = canonical.read_text(encoding="utf-8")
    (imports_dir / "fundamentals.csv").write_text("revenue\n2000\n", encoding="utf-8")

    result = apply_import_merge(base_dir=tmp_path)

    assert result["status"] == "refused_invalid_imports"
    assert canonical.read_text(encoding="utf-8") == before


def test_apply_import_merge_handles_peer_composite_keys(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "peers.csv").write_text(
        "ticker,peer_ticker,peer_group,source,as_of_date\n"
        "NVDA,AMD,semis,old,2026-01-01\n",
        encoding="utf-8",
    )
    (imports_dir / "peers.csv").write_text(
        "ticker,peer_ticker,peer_group,source,as_of_date\n"
        "NVDA,AMD,ai_semis,new,2026-05-01\n"
        "NVDA,AVGO,ai_semis,new,2026-05-01\n",
        encoding="utf-8",
    )

    result = apply_import_merge(base_dir=tmp_path)
    merged = pd.read_csv(data_dir / "peers.csv")

    assert result["status"] == "applied"
    assert len(merged) == 2
    assert set(zip(merged["ticker"], merged["peer_ticker"])) == {("NVDA", "AMD"), ("NVDA", "AVGO")}
    amd = merged.loc[merged["peer_ticker"] == "AMD"].iloc[0]
    assert amd["peer_group"] == "ai_semis"
    assert amd["source"] == "new"


def test_apply_import_merge_handles_peer_candidate_composite_keys(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "peer_candidates.csv").write_text(
        "ticker,peer_ticker,candidate_state,peer_group,source,as_of_date\n"
        "NVDA,AMD,candidate,semis,old,2026-01-01\n",
        encoding="utf-8",
    )
    (imports_dir / "peer_candidates.csv").write_text(
        "ticker,peer_ticker,candidate_state,peer_group,source,as_of_date\n"
        "NVDA,AMD,research_only,semis,new,2026-05-01\n"
        "NVDA,AVGO,candidate,semis,new,2026-05-01\n",
        encoding="utf-8",
    )

    result = apply_import_merge(base_dir=tmp_path)
    merged = pd.read_csv(data_dir / "peer_candidates.csv")

    assert result["status"] == "applied"
    assert len(merged) == 2
    assert set(zip(merged["ticker"], merged["peer_ticker"])) == {("NVDA", "AMD"), ("NVDA", "AVGO")}
    amd = merged.loc[merged["peer_ticker"] == "AMD"].iloc[0]
    assert amd["candidate_state"] == "research_only"
    assert amd["source"] == "new"


def test_apply_import_merge_preserves_existing_unknown_canonical_columns(tmp_path: Path):
    data_dir, imports_dir = _setup_dirs(tmp_path)
    (data_dir / "fundamentals.csv").write_text(
        "ticker,revenue,legacy_note\n"
        "MSFT,1000,keep_me\n",
        encoding="utf-8",
    )
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,source,as_of_date\n"
        "MSFT,1100,new,2026-05-01\n",
        encoding="utf-8",
    )

    apply_import_merge(base_dir=tmp_path)
    merged = pd.read_csv(data_dir / "fundamentals.csv")

    assert "legacy_note" in merged.columns
    assert merged.loc[0, "legacy_note"] == "keep_me"


def test_importer_json_output_is_serializable(tmp_path: Path):
    _data_dir, imports_dir = _setup_dirs(tmp_path)
    (imports_dir / "fundamentals.csv").write_text(
        "ticker,revenue,source,as_of_date\n"
        "NVDA,1000,manual,2026-05-01\n",
        encoding="utf-8",
    )

    result = preview_import_merge(base_dir=tmp_path)
    payload = json.dumps(result)

    assert "fundamentals.csv" in payload


@pytest.mark.parametrize("scope", [
    {"tickers": ""}, {"tickers": ", "}, {"tickers": []}, {"tickers": ["AAA", "ZZZ"]},
    {"files": ""}, {"files": []}, {"files": "peers.csv,missing.csv"},
])
def test_partial_or_empty_scope_cannot_become_a_broad_import(tmp_path, scope):
    data, staged = _setup_dirs(tmp_path)
    (staged / "peers.csv").write_text("ticker,peer_ticker\nAAA,BBB\nCCC,DDD\n")
    for check in (validate_imports, preview_import_merge):
        result = check(base_dir=tmp_path, **scope)
        assert result["status"] == "invalid" and result["warnings"]
    result = apply_import_merge(base_dir=tmp_path, **scope)
    assert result["status"] == "refused_invalid_imports"
    assert not (data / "peers.csv").exists()


def test_make_requires_explicit_broad_import_opt_in():
    for arg in ("ALLOW_BROAD_IMPORT_APPLY=0", "IMPORT_TICKERS= ALLOW_BROAD_IMPORT_APPLY=1",
                "IMPORT_TICKERS=AAA IMPORT_FILES="):
        command = subprocess.run(["make", "-n", "imports-apply", *arg.split()], capture_output=True)
        assert command.returncode != 0
    assert subprocess.run(["make", "-n", "imports-apply", "ALLOW_BROAD_IMPORT_APPLY=1"]).returncode == 0


def test_one_validated_stage_is_used_and_unrelated_evidence_is_preserved(tmp_path, monkeypatch):
    data, staged = _setup_dirs(tmp_path)
    canonical = data / "fundamentals.csv"
    header = "ticker,revenue,sec_cik,source,as_of_date"
    canonical.write_text(header + ",My Label\nAAA,10,000009,manual,2025-12-31,NA\nBBB,12.30,000010,manual,2025-12-31,005\n")
    original = canonical.read_bytes()
    pending = staged / "fundamentals.csv"
    pending.write_text(header + "\nAAA,20,000009,manual,2025-12-31\n")
    read_csv = pd.read_csv
    reads = []

    def replace_after_read(path, *args, **kwargs):
        frame = read_csv(path, *args, **kwargs)
        if path == pending:
            reads.append(path)
            pending.write_text(header + "\nAAA,999,000009,manual,2025-12-31\n")
        return frame

    monkeypatch.setattr(pd, "read_csv", replace_after_read)
    result = apply_import_merge(base_dir=tmp_path, tickers="AAA")
    assert reads == [pending]
    assert Path(result["applied"][0]["backup_path"]).read_bytes() == original
    saved = read_csv(canonical, dtype=str, keep_default_na=False).set_index("ticker")
    assert saved.at["AAA", "revenue"] == "20"
    assert saved.at["AAA", "My Label"] == "NA" and saved.at["AAA", "sec_cik"] == "000009"
    assert saved.at["BBB", "revenue"] == "12.30" and saved.at["BBB", "My Label"] == "005"


def test_noop_merge_does_not_rewrite_timestamp_or_create_backup(tmp_path):
    data, staged = _setup_dirs(tmp_path)
    canonical = data / "earnings.csv"
    header = "ticker,next_earnings_date,updated_at\n"
    canonical.write_text(header + "AAA,2026-08-10,2026-07-01\n")
    original = canonical.read_bytes()
    (staged / "earnings.csv").write_text(header + "AAA,2026-08-10,2026-07-02\n")
    result = apply_import_merge(base_dir=tmp_path)
    assert not result["applied"][0]["applied"]
    assert not (data / "backups").exists() and canonical.read_bytes() == original


def test_damaged_canonical_cannot_be_silently_replaced(tmp_path):
    data, staged = _setup_dirs(tmp_path)
    canonical = data / "peers.csv"
    canonical.write_text("ticker,peer_ticker\nAAA,BBB\nAAA,BBB\n")
    original = canonical.read_bytes()
    (staged / "peers.csv").write_text("ticker,peer_ticker\nAAA,CCC\n")
    result = apply_import_merge(base_dir=tmp_path)
    assert result["status"] == "refused_invalid_imports"
    assert not (data / "backups").exists() and canonical.read_bytes() == original


def test_interrupted_import_retains_original_and_removes_partial_file(tmp_path, monkeypatch):
    data, staged = _setup_dirs(tmp_path)
    canonical = data / "peers.csv"
    canonical.write_text("ticker,peer_ticker\nAAA,BBB\n")
    (staged / "peers.csv").write_text("ticker,peer_ticker\nAAA,CCC\n")
    original = canonical.read_bytes()

    def interrupted(self, handle, *args, **kwargs):
        handle.write("partial")
        raise OSError("interrupted")

    monkeypatch.setattr(pd.DataFrame, "to_csv", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        apply_import_merge(base_dir=tmp_path)
    assert canonical.read_bytes() == original
    assert [p for p in data.iterdir() if p.is_file()] == [canonical]


@pytest.fixture
def private_fundamentals(tmp_path, monkeypatch):
    monkeypatch.setenv(DATA_PROFILE_ENV, "local")
    data = tmp_path / "data/local"
    (data / "imports").mkdir(parents=True)
    header = "ticker,shares_outstanding,revenue,source,as_of_date,sec_accession,sec_filed_date\n"
    (data / "fundamentals.csv").write_text(
        header + "AAA,50,78,sec_filing_document,2025-12-31,ref-01,2026-02-15\n"
    )
    return data, header


@pytest.mark.parametrize(("row", "reason"), [
    ("AAA,50,88,sec_companyfacts,2025-09-30,ref-02,2025-11-12", "older_as_of_date"),
    ("AAA,50,88,sec_companyfacts,2025-12-31,ref-02,2026-02-10", "older_sec_filed_date"),
    ("BBB,50,88,manual,2099-09-30,,", "future_as_of_date"),
    ("BBB,50,88,manual,2025-12-31,ref-03,2099-02-15", "future_sec_filed_date"),
    ("AAA,,88,sec_companyfacts,2025-12-31,ref-01,2026-02-15", "mixed_evidence"),
    ("AAA,,88,sec_filing_document,2025-12-31,ref-02,2026-02-15", "mixed_evidence"),
    ("AAA,,88,sec_filing_document,2026-01-01,ref-01,2026-02-15", "mixed_evidence"),
    ("AAA,50,88,sec_filing_document,2025-12-31,,2026-02-15", "missing_sec_accession"),
    ("AAA,50,88,sec_companyfacts,invalid,ref-02,2026-02-15", "missing_as_of_date"),
    ("AAA,50,88,,2025-12-31,ref-01,2026-02-15", "missing_source"),
])
def test_private_fundamentals_hold_blocks_the_entire_selected_merge(tmp_path, private_fundamentals, row, reason):
    data, header = private_fundamentals
    (data / "imports/fundamentals.csv").write_text(header + row + "\nCCC,30,100,manual,2026-03-31,,\n")
    (data / "imports/peers.csv").write_text("ticker,peer_ticker\nAAA,BBB\n")
    original = (data / "fundamentals.csv").read_bytes()
    preview = preview_import_merge(base_dir=tmp_path)
    assert preview["status"] == "invalid"
    item = preview["preview"][0]
    assert item["held_rows"] == 1 and item["new_rows"] == 1 and not item["updated_rows"]
    json.dumps(preview, allow_nan=False)
    hold = item["holds"][0]
    assert reason in hold["reasons"] and hold["ticker"] == row[:3]
    if reason == "mixed_evidence":
        assert hold["retained_fields"] == ["shares_outstanding"]
    result = apply_import_merge(base_dir=tmp_path)
    assert result["status"] == "refused_invalid_imports" and not result["applied"]
    assert not (data / "backups").exists() and not (data / "peers.csv").exists()
    assert (data / "fundamentals.csv").read_bytes() == original
    assert apply_import_merge(base_dir=tmp_path, tickers="CCC", files="fundamentals.csv")["applied"][0]["applied"]


@pytest.mark.parametrize("row", [
    "AAA,,90,sec_filing_document,2025-12-31,ref-01,2026-02-15",
    "AAA,50,90,sec_companyfacts,2026-03-31,ref-02,2026-05-15",
])
def test_private_fundamentals_allow_same_evidence_correction_or_complete_new_snapshot(
    tmp_path, private_fundamentals, row
):
    data, header = private_fundamentals
    (data / "imports/fundamentals.csv").write_text(header + row + "\n")
    result = apply_import_merge(base_dir=tmp_path, tickers="AAA")
    assert result["status"] == "applied"
    merged = pd.read_csv(data / "fundamentals.csv").iloc[0]
    assert merged["revenue"] == 90 and merged["shares_outstanding"] == 50
    assert merged["sec_accession"] == row.split(",")[5]


def test_private_import_cli_discloses_evidence_conflict_and_stops(tmp_path, private_fundamentals, monkeypatch, capsys):
    from src.stock_report import main

    data, header = private_fundamentals
    (data / "imports/fundamentals.csv").write_text(header + "AAA,,90,sec_companyfacts,2025-12-31,ref-01,2026-02-15\n")
    monkeypatch.delenv(DATA_PROFILE_ENV)
    for operation in ("--preview-import-merge", "--apply-import-merge"):
        monkeypatch.setattr(sys, "argv", ["stock_report", "--project-root", str(tmp_path),
                                           "--data-dir", "data/local", operation])
        with pytest.raises(SystemExit) as error:
            main()
        assert error.value.code == 1
        message = capsys.readouterr().out
        assert "AAA" in message and "shares_outstanding" in message and "held" in message.lower()
    assert not (data / "backups").exists()


def test_explicit_local_directory_rejects_ambiguous_keys_and_mixed_undated_rows(private_fundamentals, monkeypatch):
    data, header = private_fundamentals
    monkeypatch.delenv(DATA_PROFILE_ENV)
    staged = data / "imports/fundamentals.csv"
    staged.write_text(header + "AAA,99,90,manual,,,\nAAA,100,91,manual,,,\n")
    assert apply_import_merge(data_dir=data)["status"] == "refused_invalid_imports"
    staged.write_text(header + "AAA,99,90,manual,,,\nBBB,10,33,manual,2025-11-30,,\n")
    preview = preview_import_merge(data_dir=data)
    assert preview["status"] == "invalid"
    assert preview["preview"][0]["holds"][0]["staged_as_of"] is None
    json.dumps(preview, allow_nan=False)


@pytest.mark.parametrize("column", ["source", "sec_accession"])
@pytest.mark.parametrize("marker", ["N/A", " null ", "NaN", "NA", "<NA>"])
def test_placeholder_never_counts_as_filing_evidence(private_fundamentals, tmp_path, column, marker):
    data, header = private_fundamentals
    path = data / "fundamentals.csv"
    original = path.read_bytes()
    values = ["AAA", "50", "90", "sec_filing_document", "2025-12-31", "ref-01", "2026-02-15"]
    values[header.strip().split(",").index(column)] = marker
    (data / "imports/fundamentals.csv").write_text(header + ",".join(values) + "\n")
    result = apply_import_merge(base_dir=tmp_path)
    assert result["status"] == "refused_invalid_imports"
    assert f"missing_{column}" in result["preview"][0]["holds"][0]["reasons"]
    assert path.read_bytes() == original and not (data / "backups").exists()


def test_literal_na_ticker_keeps_its_own_scope(tmp_path):
    data, staged = _setup_dirs(tmp_path)
    (staged / "peers.csv").write_text("ticker,peer_ticker\nNA,BBB\nCCC,DDD\n")
    result = apply_import_merge(base_dir=tmp_path, tickers="NA")
    assert result["status"] == "applied"
    assert (data / "peers.csv").read_text().splitlines() == ["ticker,peer_ticker", "NA,BBB"]


@pytest.mark.parametrize("selection", ["IMPORT_TICKERS=AAA,BBB", "TICKERS=AAA,BBB"])
def test_sec_shortcuts_keep_ticker_scope_and_only_select_fundamentals(selection):
    for step in ("sec-validate", "sec-preview", "sec-apply"):
        command = subprocess.check_output(["make", "-n", step, selection], text=True)
        assert '--import-tickers "AAA,BBB"' in command and '--import-files "fundamentals.csv"' in command


def test_sec_shortcuts_do_not_silently_widen_incomplete_or_conflicting_selections():
    for args in ([], ["IMPORT_TICKERS="], ["TICKERS=AAA", "IMPORT_TICKERS=BBB"],
                 ["IMPORT_TICKERS=AAA", "IMPORT_FILES=peers.csv"], ["ALLOW_BROAD_IMPORT_APPLY=0"]):
        assert subprocess.run(["make", "-n", "sec-apply", *args], capture_output=True).returncode != 0
    command = subprocess.check_output(["make", "-n", "sec-apply", "ALLOW_BROAD_IMPORT_APPLY=1"], text=True)
    assert '--import-files "fundamentals.csv"' in command and "--import-tickers" not in command
