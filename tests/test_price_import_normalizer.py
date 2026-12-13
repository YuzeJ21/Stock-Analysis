import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from src.price_import_normalizer import normalize_price_imports


@pytest.mark.parametrize("row", ["20260102,AAA,10,12,9,0,100", "20260102,BBB,10,12,9,11,100"])
def test_failed_json_staging_exits_unsuccessfully_without_a_traceback(tmp_path, monkeypatch, capsys, row):
    from src.price_import_normalizer import main

    monkeypatch.setenv("STOCK_RESEARCH_DATA_PROFILE", "local")
    source = tmp_path / "daily.csv"
    source.write_text("date,ticker,open,high,low,close,volume\n" + row + "\n")
    pending = tmp_path / "data/local/imports/prices.csv"
    pending.parent.mkdir(parents=True)
    pending.write_text("date,ticker,open,high,low,close,volume\n2026-01-01,AAA,10,12,9,11,100\n")
    original = pending.read_bytes()
    monkeypatch.setattr(sys, "argv", [
        "price_import_normalizer", "--project-root", str(tmp_path), "--input", str(source),
        "--ticker", "AAA", "--json",
    ])
    with pytest.raises(SystemExit) as error:
        main()
    output = capsys.readouterr()
    assert error.value.code != 0 and "Traceback" not in output.err
    assert pending.read_bytes() == original
    assert "ticker does not match" in output.err or json.loads(output.out)["rows_written"] == 0


def test_price_commands_use_one_private_staging_file_and_only_the_reviewed_ticker(tmp_path, monkeypatch, capsys):
    from src import data_update, paths, price_import_normalizer

    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)

    # Run the actual Make recipes with a disposable project root.
    def run(target, *args, json_result=True):
        line = subprocess.check_output(["make", "-n", target, *args], text=True).strip()
        command = shlex.split(line)
        with monkeypatch.context() as env:
            env.delenv("STOCK_RESEARCH_DATA_PROFILE", raising=False)
            if command[0].startswith("STOCK_RESEARCH_DATA_PROFILE="):
                env.setenv("STOCK_RESEARCH_DATA_PROFILE", command.pop(0).split("=", 1)[1])
            assert command[1] == "-m"
            module = {"src.price_import_normalizer": price_import_normalizer, "src.data_update": data_update}[command[2]]
            argv = [*command[2:], "--project-root", str(tmp_path)]
            env.setattr(sys, "argv", argv + (["--json"] if json_result else []))
            module.main()

    header = "date,ticker,open,high,low,close,volume\n"
    other = "2026-01-02,BBB,10,12,9,12,200\n"
    raw = tmp_path / "download folder" / "prices.csv"
    raw.parent.mkdir()
    raw.write_text(header + "2026-01-02,aaa,10,12,9,11,200\n")
    staged = tmp_path / "data/local/imports/prices.csv"
    staged.parent.mkdir(parents=True)
    staged.write_text(header + other)
    canonical = staged.parents[1] / "prices.csv"
    canonical.write_text(header + "2026-01-02,BBB,10,12,9,10,100\n")
    original = canonical.read_bytes()
    cutoff = "AS_OF=2026-01-05T00:00:00Z"
    run("price-normalize", f"INPUT={raw}", "TICKER=AAA", "RETRIEVED_AT=2026-01-04T00:00:00Z", cutoff, json_result=False)
    output = capsys.readouterr().out
    assert not (tmp_path / "data/imports/prices.csv").exists()
    assert set(pd.read_csv(staged).ticker) == {"AAA", "BBB"}
    assert f"make price-preview TICKERS=AAA {cutoff}" in output
    assert "make price-apply" not in output
    proof = []
    for target in ("price-validate", "price-preview", "price-apply"):
        run(target, "TICKERS=AAA", cutoff, *proof)
        result = json.loads(capsys.readouterr().out)
        if target == "price-preview":
            assert len(result["preview_sha256"]) == 64
            proof = [f"PREVIEW_SHA256={result['preview_sha256']}"]
        assert result["affected_tickers"] == ["AAA"]
        assert result["price_temporal_status"] == "temporal_complete"
        if target != "price-apply":
            assert canonical.read_bytes() == original
    assert pd.read_csv(canonical).set_index("ticker").close.to_dict() == {"AAA": 11, "BBB": 10}
    assert Path(result["backup_path"]).read_bytes() == original
    assert not (tmp_path / "data/prices.csv").exists()


def test_private_restage_replaces_selected_dates_and_preserves_other_staging(tmp_path):
    pending = tmp_path / "data/local/imports/prices.csv"
    pending.parent.mkdir(parents=True)
    header = "date,ticker,open,high,low,close,volume"
    pending.write_text(header + ",source_ref,Tag\n2026-01-01,AAA,10,12,9,11,30,0004,drop\n"
                       "2026-01-01,BBB,10,12,9,11,30,0005,keep\n")
    raw = tmp_path / "download.csv"
    raw.write_text(header + "\n20260102,AAA,10,12,9,11,30\n")
    result = normalize_price_imports(input_path=raw, output_path=pending, ticker="AAA")
    assert result.rows_written == 1 and any("replaced" in w.lower() for w in result.warnings)
    prices = pd.read_csv(pending, dtype=str, keep_default_na=False).set_index("ticker")
    assert len(prices) == 2 and prices.at["AAA", "date"] == "2026-01-02"
    assert prices.at["BBB", "source_ref"] == "0005" and prices.at["BBB", "Tag"] == "keep"


@pytest.mark.parametrize("bad", [
    "2026-01-03,AAA,10,12,9,0,30", "2026-01-02,AAA,10,12,9,11,30",
    "2099-01-03,AAA,10,12,9,11,30", "2026-01-05,AAA,10,12,9,11,30",
    "2026-01-03,AAA,10,12,9,11,30,extra", "01/03/2026,AAA,10,12,9,11,30",
])
def test_unsafe_private_batch_leaves_pending_file_intact(tmp_path, bad):
    pending = tmp_path / "data/local/imports/prices.csv"
    pending.parent.mkdir(parents=True)
    header = "date,ticker,open,high,low,close,volume\n"
    pending.write_text(header+"2026-01-01,AAA,10,12,9,11,30\n")
    before = pending.read_bytes()
    raw = tmp_path / "download.csv"
    raw.write_text(header + "2026-01-02,AAA,10,12,9,11,30\n" + bad + "\n")
    with pytest.raises(ValueError):
        normalize_price_imports(input_path=raw, output_path=pending, ticker="AAA", review_cutoff="2026-01-05T19:30:00Z")
    assert pending.read_bytes() == before


def test_manual_price_make_scope_is_consistent_and_apply_needs_preview():
    token = "PREVIEW_SHA256=" + "a"*64
    for target in ("price-normalize", "price-validate", "price-preview", "price-apply"):
        base = ["make", "-n", target, "INPUT=file.csv", token]
        for args in (["TICKERS=AAA", "TICKER=BBB"], ["TICKER="], ["TICKERS="]):
            assert subprocess.run(base + args, capture_output=True).returncode != 0
        cmd = shlex.split(subprocess.check_output(base+["TICKERS=AAA"], text=True))
        flag = "--ticker" if target == "price-normalize" else "--tickers"
        assert cmd[cmd.index(flag)+1] == "AAA"
        if target == "price-apply":
            assert cmd[cmd.index("--expected-preview-sha256")+1] == "a"*64
    for missing in ([], ["TICKER=AAA"], [token]):
        assert subprocess.run(["make", "-n", "price-apply", *missing], capture_output=True).returncode != 0


@pytest.mark.parametrize("ticker_column", ["ticker", "symbol"])
def test_explicit_ticker_conflict_never_changes_staging(tmp_path, ticker_column):
    raw, staged = tmp_path / "input.csv", tmp_path / "staged.csv"
    raw.write_text(f"date,{ticker_column},open,high,low,close,volume\n2026-01-02,BBB,10,12,9,11,200\n")
    staged.write_text("date,ticker,close\n2026-01-01,AAA,10\n")
    before = staged.read_bytes()
    with pytest.raises(ValueError, match="ticker"):
        normalize_price_imports(input_path=raw, output_path=staged, ticker="AAA")
    assert staged.read_bytes() == before


def test_conflicting_symbol_columns_and_reusing_staging_as_input_are_rejected(tmp_path):
    raw, staged = tmp_path / "input.csv", tmp_path / "staged.csv"
    raw.write_text("date,ticker,symbol,open,high,low,close,volume\n2026-01-02,AAA,BBB,10,12,9,11,200\n")
    with pytest.raises(ValueError, match="conflicting ticker"):
        normalize_price_imports(input_path=raw, output_path=staged)
    assert not staged.exists()
    with pytest.raises(ValueError, match="source export"):
        normalize_price_imports(input_path=raw, output_path=raw)


def test_empty_or_malformed_export_never_rewrites_existing_staging(tmp_path):
    raw, staged = tmp_path / "input.csv", tmp_path / "staged.csv"
    staged.write_text("date,ticker,close,source_ref\n2026-01-01,AAA,10,00123\n")
    before = staged.read_bytes()
    raw.write_text("date,ticker,open,high,low,volume\n2026-01-02,AAA,10,12,9,200\n")
    result = normalize_price_imports(input_path=raw, output_path=staged)
    assert result.invalid_rows == 1 and result.rows_written == 0
    assert "missing required columns: close" in result.warnings[0]
    assert staged.read_bytes() == before


def test_interrupted_price_normalization_preserves_the_previous_batch(tmp_path, monkeypatch):
    raw, staged = tmp_path / "input.csv", tmp_path / "staged.csv"
    header = "date,ticker,open,high,low,close,volume\n"
    staged.write_text(header + "2026-01-01,AAA,10,12,9,11,200\n")
    before = staged.read_bytes()
    raw.write_text(header + "2026-01-02,AAA,10,12,9,11,200\n")
    def interrupt(*args):
        raise OSError("simulated interruption")
    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(OSError, match="interruption"):
        normalize_price_imports(input_path=raw, output_path=staged)
    assert staged.read_bytes() == before
    assert set(tmp_path.iterdir()) == {raw, staged}


def test_yahoo_style_csv_normalizes_with_ticker(tmp_path: Path):
    raw = tmp_path / "data" / "raw" / "prices" / "NVDA.csv"
    output = tmp_path / "data" / "imports" / "prices.csv"
    raw.parent.mkdir(parents=True)
    raw.write_text(
        "Date,Open,High,Low,Close,Adj Close,Volume\n"
        "2026-01-02,100,105,99,104,103.5,123456\n",
        encoding="utf-8",
    )

    result = normalize_price_imports(
        input_path=raw,
        output_path=output,
        ticker="NVDA",
        source="yahoo_manual",
        as_of_date="2026-01-03",
    )
    staged = pd.read_csv(output)

    assert result.rows_read == 1
    assert result.rows_written == 1
    assert staged.iloc[0]["ticker"] == "NVDA"
    assert staged.iloc[0]["adjusted_close"] == 103.5
    assert staged.iloc[0]["source"] == "yahoo_manual"


def test_normalizer_preserves_explicit_source_reference_and_retrieval_timestamp(tmp_path: Path):
    raw = tmp_path / "NVDA.csv"
    output = tmp_path / "imports" / "prices.csv"
    raw.write_text(
        "Date,Open,High,Low,Close,Adj Close,Volume\n"
        "2026-01-02,100,105,99,104,103.5,123456\n",
        encoding="utf-8",
    )

    normalize_price_imports(
        input_path=raw,
        output_path=output,
        ticker="NVDA",
        source="approved_prices",
        source_ref="https://example.test/prices/NVDA/2026-01-02",
        retrieved_at="2026-01-03T23:00:00Z",
        review_cutoff="2026-01-04T00:00:00Z",
        as_of_date="2026-01-02",
    )
    staged = pd.read_csv(output)

    assert staged.iloc[0]["source"] == "approved_prices"
    assert staged.iloc[0]["source_ref"] == "https://example.test/prices/NVDA/2026-01-02"
    assert staged.iloc[0]["retrieved_at"] == "2026-01-03T23:00:00+00:00"


@pytest.mark.parametrize(
    ("retrieved_at", "review_cutoff", "reason"),
    [
        ("2026-01-03T23:00:00", "2026-01-04T00:00:00Z", "retrieved_at_timezone_required"),
        ("2026-01-02T23:59:59Z", "2026-01-04T00:00:00Z", "retrieved_before_observation_available"),
        ("2026-01-04T00:00:01Z", "2026-01-04T00:00:00Z", "retrieved_after_review_cutoff"),
        ("2026-01-03T23:00:00Z", None, "review_cutoff_required"),
    ],
)
def test_normalizer_rejects_invalid_retrieval_lineage_before_writing(
    tmp_path: Path,
    retrieved_at: str,
    review_cutoff: str | None,
    reason: str,
):
    raw = tmp_path / "NVDA.csv"
    output = tmp_path / "imports" / "prices.csv"
    raw.write_text(
        "Date,Open,High,Low,Close,Volume\n"
        "2026-01-02,100,105,99,104,123456\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=reason):
        normalize_price_imports(
            input_path=raw,
            output_path=output,
            ticker="NVDA",
            source="approved_prices",
            source_ref="https://example.test/NVDA",
            retrieved_at=retrieved_at,
            review_cutoff=review_cutoff,
        )

    assert not output.exists()


def test_normalizer_does_not_invent_source_reference_or_retrieval_timestamp(tmp_path: Path):
    raw = tmp_path / "NVDA.csv"
    output = tmp_path / "imports" / "prices.csv"
    raw.write_text(
        "Date,Open,High,Low,Close,Volume\n"
        "2026-01-02,100,105,99,104,123456\n",
        encoding="utf-8",
    )

    normalize_price_imports(
        input_path=raw,
        output_path=output,
        ticker="NVDA",
        source="manual",
        as_of_date="2026-01-03",
    )
    staged = pd.read_csv(output)

    assert "source_ref" in staged.columns
    assert "retrieved_at" in staged.columns
    assert pd.isna(staged.iloc[0]["source_ref"])
    assert pd.isna(staged.iloc[0]["retrieved_at"])


def test_generic_csv_with_ticker_column_normalizes(tmp_path: Path):
    raw = tmp_path / "data" / "raw" / "prices" / "prices.csv"
    output = tmp_path / "data" / "imports" / "prices.csv"
    raw.parent.mkdir(parents=True)
    raw.write_text(
        "date,ticker,open,high,low,close,volume,adjusted_close,source\n"
        "2026-01-02,msft,200,202,199,201,200000,200.5,manual_export\n",
        encoding="utf-8",
    )

    result = normalize_price_imports(input_path=raw, output_path=output, source="generic_manual", as_of_date="2026-01-03")
    staged = pd.read_csv(output)

    assert result.affected_tickers == ["MSFT"]
    assert staged.iloc[0]["ticker"] == "MSFT"


def test_configurable_column_mapping_works(tmp_path: Path):
    raw = tmp_path / "raw.csv"
    output = tmp_path / "imports" / "prices.csv"
    raw.write_text(
        "when,symbol,o,h,l,c,v,adj\n"
        "2026-01-02,avgo,10,11,9,10.5,1000,10.4\n",
        encoding="utf-8",
    )

    normalize_price_imports(
        input_path=raw,
        output_path=output,
        source="mapped_manual",
        as_of_date="2026-01-03",
        column_mapping={
            "date": "when",
            "ticker": "symbol",
            "open": "o",
            "high": "h",
            "low": "l",
            "close": "c",
            "volume": "v",
            "adjusted_close": "adj",
        },
    )
    staged = pd.read_csv(output)

    assert staged.iloc[0]["ticker"] == "AVGO"
    assert staged.iloc[0]["adjusted_close"] == 10.4


def test_duplicate_date_ticker_rows_keep_last(tmp_path: Path):
    raw = tmp_path / "NVDA.csv"
    output = tmp_path / "imports" / "prices.csv"
    raw.write_text(
        "Date,Open,High,Low,Close,Adj Close,Volume\n"
        "2026-01-02,100,105,99,104,103,1000\n"
        "2026-01-02,101,106,100,105,104,1100\n",
        encoding="utf-8",
    )

    result = normalize_price_imports(input_path=raw, output_path=output, ticker="NVDA", source="manual", as_of_date="2026-01-03")
    staged = pd.read_csv(output)

    assert result.duplicate_rows == 1
    assert len(staged) == 1
    assert staged.iloc[0]["close"] == 105


def test_invalid_price_rows_are_skipped_and_reported(tmp_path: Path):
    raw = tmp_path / "NVDA.csv"
    output = tmp_path / "imports" / "prices.csv"
    raw.write_text(
        "Date,Open,High,Low,Close,Adj Close,Volume\n"
        "2026-01-02,100,99,101,104,103,1000\n"
        "2026-01-03,100,105,99,0,0,1000\n"
        "2026-01-04,100,105,99,104,103,1000\n",
        encoding="utf-8",
    )

    result = normalize_price_imports(input_path=raw, output_path=output, ticker="NVDA", source="manual", as_of_date="2026-01-05")
    staged = pd.read_csv(output)

    assert result.invalid_rows == 2
    assert len(staged) == 1
    assert staged.iloc[0]["date"] == "2026-01-04"


def test_normalizer_does_not_mutate_canonical_prices(tmp_path: Path):
    data_dir = tmp_path / "data"
    raw = data_dir / "raw" / "prices" / "NVDA.csv"
    output = data_dir / "imports" / "prices.csv"
    canonical = data_dir / "prices.csv"
    raw.parent.mkdir(parents=True)
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text("date,ticker,adj_close,volume\n2026-01-01,NVDA,100,1000\n", encoding="utf-8")
    before = canonical.read_text(encoding="utf-8")
    raw.write_text("Date,Open,High,Low,Close,Volume\n2026-01-02,100,105,99,104,123456\n", encoding="utf-8")

    normalize_price_imports(input_path=raw, output_path=output, ticker="NVDA", source="manual", as_of_date="2026-01-03")

    assert canonical.read_text(encoding="utf-8") == before
    assert output.exists()
