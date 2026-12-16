from pathlib import Path

import pytest

from src.providers.local_importer import apply_import_merge, preview_import_merge, validate_imports


@pytest.fixture
def data(tmp_path: Path) -> Path:
    root = tmp_path / "data/local"
    (root / "imports").mkdir(parents=True)
    return root


@pytest.mark.parametrize("filename,header,row", [
    ("fundamentals.csv", "ticker,revenue,source,as_of_date", "AAA,10,manual,2024-01-01"),
    ("peers.csv", "ticker,peer_ticker,source,as_of_date", "AAA,BBB,filing,2024-01-01"),
])
@pytest.mark.parametrize("extra", ["source", "Source", " AS-OF DATE "])
@pytest.mark.parametrize("saved", [False, True])
def test_ambiguous_headers_never_replace_saved_data(data, filename, header, row, extra, saved):
    canonical = data / filename
    staged = data / "imports" / filename
    valid = f"{header}\n{row}\n"
    invalid = f'\ufeff{header},"{extra}"\n{row},conflicting\n'
    canonical.write_text(invalid if saved else valid)
    staged.write_text(valid if saved else invalid)
    before = canonical.read_bytes()
    if not saved:
        assert validate_imports(data_dir=data)["status"] == "invalid"
    preview = preview_import_merge(data_dir=data)
    assert preview["status"] == "invalid"
    assert "duplicate" in " ".join(preview["preview"][0]["warnings"]).lower()
    assert apply_import_merge(data_dir=data)["status"] == "refused_invalid_imports"
    assert canonical.read_bytes() == before and not (data / "backups").exists()


@pytest.mark.parametrize("field,bad", [
    ("sec_filed_date", "not-a-date"),
    ("sec_filed_date", "2025-02-29"),
    ("sec_filed_date", "10/03/2025"),
    ("sec_filed_date", "2025-03-03 14:29:00"),
    ("as_of_date", "2026-13-04"),
    ("updated_at", "2024-02"),
])
def test_date_errors_survive_normalization_and_narrow_selection_can_recover(data, field, bad):
    saved = data / "fundamentals.csv"
    header = "ticker,source,revenue,as_of_date,sec_filed_date,updated_at\n"
    valid = "GOOD,manual,100,2024-02-29 00:00:00,2024-03-15T00:00:00,2024-03-15T00:30:00+00:00\n"
    row = ["BAD", "filing", "100", "2024-02-29", "2024-03-15", "2024-03-15"]
    row[header.strip().split(",").index(field)] = bad
    (data / "imports/fundamentals.csv").write_text(header + ",".join(row) + "\n" + valid)
    assert validate_imports(data_dir=data)["status"] == "invalid"
    preview = preview_import_merge(data_dir=data)["preview"][0]
    assert preview["held_rows"] == preview["new_rows"] == 1
    assert f"invalid_{field}" in preview["holds"][0]["reasons"]
    assert apply_import_merge(data_dir=data)["status"] == "refused_invalid_imports"
    assert not saved.exists()
    result = apply_import_merge(data_dir=data, tickers="GOOD")
    assert result["status"] == "applied"
    assert "GOOD,manual,100,2024-02-29,2024-03-15," in saved.read_text()
    assert "BAD" not in saved.read_text()


def test_invalid_canonical_filing_date_cannot_disappear_during_comparison(data):
    saved = data / "fundamentals.csv"
    header = "ticker,source,revenue,as_of_date,sec_filed_date\n"
    saved.write_text(header + "AAA,filing,100,2024-01-01,2024-12-40\n")
    (data / "imports/fundamentals.csv").write_text(header + "AAA,filing,99,2024-01-01,\n")
    before = saved.read_bytes()
    result = apply_import_merge(data_dir=data)
    assert result["status"] == "refused_invalid_imports"
    assert "date" in " ".join(result["preview"][0]["warnings"]).lower()
    assert saved.read_bytes() == before and not (data / "backups").exists()


@pytest.mark.parametrize("saved,staged", [
    (None, "7,8"),
    ("7,7", ",8"),
    ("7,7", "8,"),
    ("7,8", ","),
])
def test_conflicting_cash_flow_aliases_block_new_rows_and_sparse_updates(data, saved, staged):
    header = "ticker,revenue,source,as_of_date,free_cash_flow,fcf\n"
    path = data / "fundamentals.csv"
    if saved:
        path.write_text(header + f"AAA,70,filing,2025-01-01,{saved}\n")
    (data / "imports/fundamentals.csv").write_text(header + f"AAA,71,filing,2025-01-01,{staged}\n")
    preview = preview_import_merge(data_dir=data)["preview"][0]
    assert preview["held_rows"] == 1
    assert "conflicting_free_cash_flow" in preview["holds"][0]["reasons"]
    assert apply_import_merge(data_dir=data)["status"] == "refused_invalid_imports"
    assert not (data / "backups").exists()
    if saved:
        assert path.read_text() == header + f"AAA,70,filing,2025-01-01,{saved}\n"
    else:
        assert not path.exists()


@pytest.mark.parametrize("saved,staged", [
    ("7,8", "8,"),
    ("7,8", "0,0"),
    ("7,8", "12.0,12"),
    (",8", ",9"),
    ("7,", "8,"),
])
def test_consistent_alias_repairs_and_single_source_updates_remain_valid(data, saved, staged):
    header = "ticker,revenue,source,as_of_date,free_cash_flow,fcf\n"
    (data / "fundamentals.csv").write_text(header + f"AAA,70,filing,2025-01-01,{saved}\n")
    (data / "imports/fundamentals.csv").write_text(header + f"AAA,71,filing,2025-01-01,{staged}\n")
    assert apply_import_merge(data_dir=data)["status"] == "applied"
