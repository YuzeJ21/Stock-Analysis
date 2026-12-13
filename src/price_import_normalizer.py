from __future__ import annotations

import argparse
import csv
import json
import shlex
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from src.paths import format_path_context, resolve_data_profile, resolve_project_root
from src.csv_publication import atomic_write_frame as atomic_write_price_frame
from src.price_import_rows import unambiguous_daily_dates, valid_daily_bar_mask
from src.price_lineage_temporal import observation_blockers, review_daily_price_retrieval


STAGED_PRICE_COLUMNS = [
    "date",
    "ticker",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "adjusted_close",
    "source",
    "source_ref",
    "retrieved_at",
    "as_of_date",
    "notes",
]


@dataclass
class PriceNormalizationResult:
    input_files: list[str]
    output_path: str
    rows_read: int
    rows_written: int
    rows_skipped: int
    duplicate_rows: int
    invalid_rows: int
    affected_tickers: list[str]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_header(value: str) -> str:
    normalized = (
        str(value)
        .strip()
        .replace("*", "")
        .replace("%", "pct")
        .replace("/", "_")
        .replace(" ", "_")
        .replace("-", "_")
        .lower()
    )
    while "__" in normalized:
        normalized = normalized.replace("__", "_")
    return normalized


def read_price_export(handle: Iterable[str], *, row_limit: int | None = None) -> pd.DataFrame:
    """Keep dates and symbols literal. Do not let a shifted row become a CSV index."""
    reader = csv.reader(handle, strict=True)
    header = [_normalize_header(key) for key in next(reader, ())]
    if not header or not all(header) or len(header) != len(set(header)):
        raise ValueError("Use a CSV with one nonempty header for each column.")
    if sum(name in header for name in ("adj_close", "adjusted_close", "adj_close_adjusted", "adjusted")) > 1:
        raise ValueError("Keep only one adjusted close column.")
    rows = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(header):
            raise ValueError("A CSV row has a different number of columns than the header.")
        if row_limit is not None and len(rows) >= row_limit:
            raise ValueError(f"Choose a shorter export with at most {row_limit:,} daily records.")
        rows.append(row)
    return pd.DataFrame(rows, columns=header)


def _read_csv(path: Path) -> pd.DataFrame:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return read_price_export(handle)


def _column_map_from_args(args: argparse.Namespace) -> dict[str, str]:
    mapping = {
        "date": args.date_col,
        "ticker": args.ticker_col,
        "open": args.open_col,
        "high": args.high_col,
        "low": args.low_col,
        "close": args.close_col,
        "volume": args.volume_col,
        "adjusted_close": args.adjusted_close_col,
    }
    return {target: _normalize_header(source) for target, source in mapping.items() if source}


def _resolve_source_column(frame: pd.DataFrame, target: str, explicit_mapping: dict[str, str]) -> str | None:
    if target in explicit_mapping:
        return explicit_mapping[target] if explicit_mapping[target] in frame.columns else None
    candidates = {
        "date": ("date",),
        "ticker": ("ticker", "symbol"),
        "open": ("open",),
        "high": ("high",),
        "low": ("low",),
        "close": ("close",),
        "volume": ("volume",),
        "adjusted_close": ("adjusted_close", "adj_close", "adj_close_adjusted", "adjusted"),
    }[target]
    for candidate in candidates:
        if candidate in frame.columns:
            return candidate
    return None


def _input_paths(input_path: Path | None, input_dir: Path | None) -> list[Path]:
    paths: list[Path] = []
    if input_path is not None:
        paths.append(input_path)
    if input_dir is not None:
        paths.extend(sorted(path for path in input_dir.iterdir() if path.suffix.lower() == ".csv"))
    return paths


def normalize_export_frame(
    frame: pd.DataFrame,
    path: Path,
    *,
    ticker: str | None,
    source: str,
    source_ref: str | None,
    retrieved_at: str | None,
    review_cutoff: str | None,
    as_of_date: str,
    explicit_mapping: dict[str, str],
    strict_dates: bool = False,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    rows_read = len(frame)
    warnings: list[str] = []
    output = pd.DataFrame()
    required_targets = ("date", "open", "high", "low", "close", "volume")
    missing_required: list[str] = []
    for target in required_targets:
        source_column = _resolve_source_column(frame, target, explicit_mapping)
        if source_column is None:
            missing_required.append(target)
        else:
            output[target] = frame[source_column]

    ticker_column = _resolve_source_column(frame, "ticker", explicit_mapping)
    if "ticker" in frame and "symbol" in frame:
        symbols = frame["symbol"].astype("string").str.strip().str.upper()
        codes = frame["ticker"].astype("string").str.strip().str.upper()
        if not codes.eq(symbols).fillna(False).all():
            raise ValueError(f"{path.name}: conflicting ticker and symbol columns.")
    if ticker_column is None and "ticker" in explicit_mapping:
        raise ValueError(f"{path.name}: mapped ticker column is missing.")
    if ticker_column is not None:
        output["ticker"] = frame[ticker_column]
        if ticker is not None:
            symbols = output["ticker"].astype("string").str.strip().str.upper()
            if not symbols.eq(ticker.strip().upper()).fillna(False).all():
                raise ValueError(f"{path.name}: ticker does not match the requested selection.")
    elif ticker:
        output["ticker"] = ticker
    else:
        warnings.append(f"{path.name}: no ticker column found; pass --ticker for tickerless exports.")
        return pd.DataFrame(columns=STAGED_PRICE_COLUMNS), {
            "rows_read": rows_read,
            "rows_skipped": rows_read,
            "duplicate_rows": 0,
            "invalid_rows": rows_read,
            "warnings": warnings,
        }

    if missing_required:
        warnings.append(f"{path.name}: missing required columns: {', '.join(missing_required)}.")
        return pd.DataFrame(columns=STAGED_PRICE_COLUMNS), {
            "rows_read": rows_read,
            "rows_skipped": rows_read,
            "duplicate_rows": 0,
            "invalid_rows": rows_read,
            "warnings": warnings,
        }

    adjusted_column = _resolve_source_column(frame, "adjusted_close", explicit_mapping)
    output["adjusted_close"] = frame[adjusted_column] if adjusted_column is not None else output["close"]
    adjusted_supplied = output["adjusted_close"].astype("string").str.strip().ne("").fillna(False)
    output["ticker"] = output["ticker"].astype("string").str.upper().str.strip()
    dates = output["date"].astype("string").str.strip()
    if strict_dates and not unambiguous_daily_dates(dates).all():
        raise ValueError("Use unambiguous trading dates in YYYY-MM-DD or YYYYMMDD format.")
    output["date"] = pd.to_datetime(dates, errors="coerce", format="mixed")
    for column in ("open", "high", "low", "close", "volume", "adjusted_close"):
        output[column] = pd.to_numeric(output[column], errors="coerce")

    valid_mask = output["ticker"].str.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", na=False)
    valid_mask &= output["date"].notna()
    valid_mask &= valid_daily_bar_mask(output, adjusted_column="adjusted_close")
    valid_mask &= ~adjusted_supplied | output["adjusted_close"].notna()
    invalid_rows = int((~valid_mask).sum())
    if invalid_rows:
        warnings.append(f"{path.name}: skipped {invalid_rows} invalid price row(s).")
    output = output.loc[valid_mask].copy()
    if output.empty:
        return pd.DataFrame(columns=STAGED_PRICE_COLUMNS), {
            "rows_read": rows_read,
            "rows_skipped": rows_read,
            "duplicate_rows": 0,
            "invalid_rows": invalid_rows,
            "warnings": warnings,
        }

    duplicate_rows = int(output.duplicated(subset=["date", "ticker"], keep="last").sum())
    if duplicate_rows:
        warnings.append(f"{path.name}: deduplicated {duplicate_rows} duplicate date+ticker row(s), keeping the last row.")
    output = output.drop_duplicates(subset=["date", "ticker"], keep="last")
    normalized_retrieved_at = retrieved_at or ""
    if retrieved_at:
        temporal_failures: list[str] = []
        normalized_values: set[str] = set()
        for row_number, observation_date in output["date"].items():
            temporal = review_daily_price_retrieval(
                observation_date,
                retrieved_at,
                review_cutoff=review_cutoff,
            )
            if temporal.blockers:
                temporal_failures.append(
                    f"{path.name} row {row_number + 2}: " + ", ".join(temporal.blockers)
                )
            else:
                normalized_values.add(temporal.retrieved_at)
        if temporal_failures:
            raise ValueError("; ".join(temporal_failures))
        if len(normalized_values) != 1:
            raise ValueError(f"{path.name}: retrieval normalization was not deterministic")
        normalized_retrieved_at = normalized_values.pop()
    output["date"] = output["date"].dt.date.astype(str)
    output["source"] = source
    output["source_ref"] = source_ref or ""
    output["retrieved_at"] = normalized_retrieved_at
    output["as_of_date"] = as_of_date
    output["notes"] = f"Normalized from {path.name}"
    output = output.reindex(columns=STAGED_PRICE_COLUMNS)
    rows_skipped = invalid_rows + duplicate_rows
    return output, {
        "rows_read": rows_read,
        "rows_skipped": rows_skipped,
        "duplicate_rows": duplicate_rows,
        "invalid_rows": invalid_rows,
        "warnings": warnings,
    }


def _load_existing_staged(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=STAGED_PRICE_COLUMNS)
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    frame.columns = [
        _normalize_header(c) if _normalize_header(c) in (*STAGED_PRICE_COLUMNS, "adj_close") else c
        for c in frame.columns
    ]
    if not {"date", "ticker"}.issubset(frame) or not frame.columns.is_unique:
        raise ValueError("Check the existing staged price keys before replacing any rows.")
    if "adj_close" in frame.columns and "adjusted_close" not in frame.columns:
        frame = frame.rename(columns={"adj_close": "adjusted_close"})
    for column in STAGED_PRICE_COLUMNS:
        if column not in frame.columns:
            frame[column] = pd.NA
    return frame


def normalize_price_imports(
    *,
    input_path: Path | None = None,
    input_dir: Path | None = None,
    output_path: Path,
    ticker: str | None = None,
    source: str = "generic_manual",
    source_ref: str | None = None,
    retrieved_at: str | None = None,
    review_cutoff: str | None = None,
    as_of_date: str | None = None,
    column_mapping: dict[str, str] | None = None,
) -> PriceNormalizationResult:
    paths = _input_paths(input_path, input_dir)
    if not paths:
        raise ValueError("No input CSV files were provided.")
    if any(path.resolve() == output_path.resolve() for path in paths):
        raise ValueError("The staged price file cannot also be a source export.")
    today = datetime.now(timezone.utc).date()
    as_of_date = as_of_date or today.isoformat()
    private = output_path.resolve().parts[-4:] == ("data", "local", "imports", "prices.csv")
    column_mapping = column_mapping or {}
    normalized_frames: list[pd.DataFrame] = []
    rows_read = 0
    rows_skipped = 0
    duplicate_rows = 0
    invalid_rows = 0
    warnings: list[str] = []
    for path in paths:
        frame, summary = normalize_export_frame(
            _read_csv(path),
            path,
            ticker=ticker,
            source=source,
            source_ref=source_ref,
            retrieved_at=retrieved_at,
            review_cutoff=review_cutoff,
            as_of_date=as_of_date,
            explicit_mapping=column_mapping,
            strict_dates=private,
        )
        normalized_frames.append(frame)
        rows_read += int(summary["rows_read"])
        rows_skipped += int(summary["rows_skipped"])
        duplicate_rows += int(summary["duplicate_rows"])
        invalid_rows += int(summary["invalid_rows"])
        warnings.extend(summary["warnings"])

    staged_new = pd.concat(normalized_frames, ignore_index=True) if normalized_frames else pd.DataFrame(columns=STAGED_PRICE_COLUMNS)
    if not staged_new.empty:
        combined_duplicate_rows = int(staged_new.duplicated(subset=["date", "ticker"], keep="last").sum())
        if combined_duplicate_rows:
            warnings.append(f"Combined inputs: deduplicated {combined_duplicate_rows} duplicate date+ticker row(s), keeping the last row.")
            duplicate_rows += combined_duplicate_rows
            rows_skipped += combined_duplicate_rows
        staged_new = staged_new.drop_duplicates(subset=["date", "ticker"], keep="last")

        existing = _load_existing_staged(output_path)
        if private:
            if rows_skipped or any(frame.empty for frame in normalized_frames):
                raise ValueError("Repair invalid or duplicate rows before replacing a staged company. No rows were staged.")
            for day in staged_new["date"].unique():
                blockers = observation_blockers(
                    datetime.fromisoformat(day).date(), today=today, review_cutoff=review_cutoff,
                )
                if blockers:
                    raise ValueError(f"{day}: {', '.join(blockers)}. No rows were staged.")
            replaced = existing["ticker"].str.strip().str.upper().isin(staged_new["ticker"])
            if replaced.any():
                warnings.append(f"Replaced {int(replaced.sum())} previous staged rows for the selected tickers.")
                existing = existing.loc[~replaced]
        combined = pd.concat([existing, staged_new], ignore_index=True)
        if not private:
            combined = combined.drop_duplicates(subset=["date", "ticker"], keep="last")
        combined = combined.sort_values(["ticker", "date"]).reset_index(drop=True)
        atomic_write_price_frame(combined, output_path)
    affected = sorted(staged_new["ticker"].dropna().astype(str).unique().tolist()) if not staged_new.empty else []
    return PriceNormalizationResult(
        input_files=[str(path) for path in paths],
        output_path=str(output_path),
        rows_read=rows_read,
        rows_written=len(staged_new),
        rows_skipped=rows_skipped,
        duplicate_rows=duplicate_rows,
        invalid_rows=invalid_rows,
        affected_tickers=affected,
        warnings=warnings,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage local OHLCV files for the selected research profile.")
    parser.add_argument("--project-root", help="Project root. Defaults to this repository.")
    parser.add_argument("--input", help="Input CSV file, such as data/raw/prices/NVDA.csv.")
    parser.add_argument("--input-dir", help="Directory of input CSV files, such as data/raw/prices.")
    parser.add_argument("--output", help="Staged CSV path. Defaults to the selected profile's imports/prices.csv.")
    parser.add_argument("--ticker", help="Expected ticker. Supplies the symbol for tickerless exports.")
    parser.add_argument("--source", default="generic_manual", help="Source label to write into the import CSV.")
    parser.add_argument("--source-ref", help="Durable reviewed reference for the exact source payload or row batch.")
    parser.add_argument("--retrieved-at", help="Explicit source retrieval timestamp; no default is generated.")
    parser.add_argument("--review-cutoff", help="Explicit timezone-aware cutoff for retrieval review.")
    parser.add_argument("--as-of-date", help="As-of date metadata. Defaults to today.")
    parser.add_argument("--date-col")
    parser.add_argument("--ticker-col")
    parser.add_argument("--open-col")
    parser.add_argument("--high-col")
    parser.add_argument("--low-col")
    parser.add_argument("--close-col")
    parser.add_argument("--volume-col")
    parser.add_argument("--adjusted-close-col")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args()

    project_root = resolve_project_root(args.project_root)
    input_path = Path(args.input) if args.input else None
    input_dir = Path(args.input_dir) if args.input_dir else None
    profile = resolve_data_profile(project_root=project_root)
    default_stage = profile.data_dir / "imports/prices.csv"
    output_path = Path(args.output) if args.output else default_stage
    if input_path is not None and not input_path.is_absolute():
        input_path = project_root / input_path
    if input_dir is not None and not input_dir.is_absolute():
        input_dir = project_root / input_dir
    if not output_path.is_absolute():
        output_path = project_root / output_path

    try:
        result = normalize_price_imports(
            input_path=input_path,
            input_dir=input_dir,
            output_path=output_path,
            ticker=args.ticker,
            source=args.source,
            source_ref=args.source_ref,
            retrieved_at=args.retrieved_at,
            review_cutoff=args.review_cutoff,
            as_of_date=args.as_of_date,
            column_mapping=_column_map_from_args(args),
        )
    except (ValueError, csv.Error, OSError) as exc:
        parser.error(str(exc))
    payload = result.to_dict()
    if args.json:
        print(json.dumps(payload, indent=2))
        if not result.rows_written:
            raise SystemExit(1)
        return
    print(format_path_context(project_root, profile.data_dir, profile.outputs_dir))
    for key, value in payload.items():
        print(f"{key}: {value}")
    if not result.rows_written:
        parser.error("No usable rows. Existing staging is unchanged.")
    if output_path != default_stage:
        print("Custom destination. Review the staged file before importing it.")
        return
    scope = ",".join(result.affected_tickers)
    print("Review validation and preview before deciding whether to apply changes.")
    if profile.name == "local" and project_root == resolve_project_root():
        cutoff = f" AS_OF={shlex.quote(args.review_cutoff)}" if args.review_cutoff else ""
        for action in ("validate", "preview"):
            print(f"make price-{action} TICKERS={scope}{cutoff}")
    else:
        for flag in ("--validate-price-imports", "--preview-price-import-merge"):
            command = ["python3", "-m", "src.data_update", flag, "--data-dir", str(profile.data_dir), "--tickers", scope]
            if args.review_cutoff:
                command.extend(["--review-cutoff", args.review_cutoff])
            print(shlex.join(command))


if __name__ == "__main__":
    main()
