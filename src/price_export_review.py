"""Compare a single daily price export in memory, without staging or publishing it."""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from src.observation_recency import evaluate_observation_rows
from src.price_import_normalizer import _normalize_header, normalize_export_frame, read_price_export
from src.price_import_rows import unambiguous_daily_dates
from src.price_lineage_temporal import observation_blockers


MAX_EXPORT_BYTES = 1024 * 1024
_COLUMNS = ("open", "high", "low", "close", "adjusted_close", "volume")
_REVIEW_COLUMNS = ("Date", "Change", "Saved close", "CSV close", "Fields changed")


@dataclass(frozen=True)
class PriceExportReview:
    ticker: str
    saved_through: str
    export_through: str
    projected_through: str
    saved_state: str
    projected_state: str
    row_count: int
    new_rows: int
    changed_rows: int
    unchanged_rows: int
    changes: pd.DataFrame


def _read_export(raw: bytes, ticker: str, as_of: date, confirm_tickerless: bool) -> pd.DataFrame:
    if not raw or len(raw) > MAX_EXPORT_BYTES or b"\0" in raw:
        raise ValueError("Choose a nonempty UTF-8 price CSV up to 1 MiB.")
    try:
        frame = read_price_export(io.StringIO(raw.decode("utf-8-sig"), newline=""), row_limit=10_000)
    except (UnicodeError, csv.Error):
        raise ValueError("The file could not be read as a UTF-8 price CSV.") from None
    if not {"date", "open", "high", "low", "close", "volume"}.issubset(frame) or frame.empty:
        raise ValueError("Include daily rows with Date, Open, High, Low, Close and Volume.")
    if not {"ticker", "symbol"}.intersection(frame) and not confirm_tickerless:
        raise ValueError("This file has no ticker column. Confirm that every row belongs to the selected company.")
    if not unambiguous_daily_dates(frame["date"]).all():
        raise ValueError("Use unambiguous trading dates in YYYY-MM-DD or YYYYMMDD format.")
    try:
        rows, counts = normalize_export_frame(
            frame, Path("export.csv"), ticker=ticker, source="generic_manual", source_ref=None,
            retrieved_at=None, review_cutoff=None, as_of_date=as_of.isoformat(), explicit_mapping={},
        )
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Check that all ticker and symbol entries match the selected company.") from None
    if counts["duplicate_rows"]:
        raise ValueError("Remove duplicate trading dates and compare the file again.")
    if counts["invalid_rows"]:
        raise ValueError("Check the trading dates, daily price ranges and volume. Every row must be valid.")
    if observation_blockers(date.fromisoformat(rows["date"].max()), today=as_of, review_cutoff=None):
        raise ValueError("Remove trading dates after the review date.")
    return rows


def _number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _saved_prices(path: Path, ticker: str) -> dict[str, dict]:
    """Stream the full profile, retaining only the selected company's observations."""
    prices = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            columns = [_normalize_header(name) for name in next(reader, ())]
            columns = ["adjusted_close" if name == "adj_close" else name for name in columns]
            if not {"date", "ticker", "close"}.issubset(columns) or len(set(columns)) != len(columns):
                raise ValueError("Check the saved price file for missing or duplicate columns.")
            position = columns.index("ticker")
            for values in reader:
                if not values:
                    continue
                if len(values) != len(columns):
                    raise ValueError("Check the saved price file for incomplete rows.")
                if values[position].strip().upper() != ticker:
                    continue
                record = dict(zip(columns, values, strict=True))
                day = record["date"].strip()
                if day in prices:
                    raise ValueError("Check the duplicate trading dates in saved prices before comparing.")
                record.setdefault("adjusted_close", record["close"])
                prices[day] = record
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, csv.Error):
        raise ValueError("Saved prices could not be read. Check the local file and try again.") from None
    return prices


def review_price_export(
    raw: bytes, *, ticker: str, data_dir: Path, as_of: date, confirm_tickerless: bool = False,
) -> PriceExportReview:
    """Show differences in market values only. Source and retrieval checks still apply at import."""
    ticker = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", ticker):
        raise ValueError("Choose a valid company ticker.")
    incoming = _read_export(raw, ticker, as_of, confirm_tickerless)
    saved = _saved_prices(data_dir / "prices.csv", ticker)
    before = evaluate_observation_rows(saved.values(), selected_ticker=ticker, as_of=as_of).selected_ticker
    changes = []
    added = 0
    for record in incoming.sort_values("date", ascending=False).to_dict("records"):
        day = record["date"]
        prior = saved.get(day)
        if prior is None:
            added += 1
            fields = ""
        else:
            fields = ", ".join(
                field.replace("_", " ") for field in _COLUMNS
                if _number(record[field]) != _number(prior.get(field))
            )
            if not fields:
                continue
        changes.append((day, "New" if prior is None else "Changed", _number(prior["close"]) if prior else None,
                        record["close"], fields))
        saved[day] = record
    projected = evaluate_observation_rows(saved.values(), selected_ticker=ticker, as_of=as_of).selected_ticker
    return PriceExportReview(
        ticker=ticker, saved_through=before.through_date, export_through=incoming["date"].max(),
        projected_through=projected.through_date, saved_state=before.state, projected_state=projected.state,
        row_count=len(incoming), new_rows=added, changed_rows=len(changes) - added,
        unchanged_rows=len(incoming) - len(changes), changes=pd.DataFrame(changes, columns=_REVIEW_COLUMNS),
    )
