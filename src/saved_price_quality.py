"""On-demand, read-only checks on the owner's saved daily price values."""

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.price_import_rows import daily_bar_issues


@dataclass(frozen=True)
class SavedPriceCheck:
    rows: int
    flagged: int
    tickers: int
    latest_flagged: int
    summary: pd.DataFrame


def _version(path: Path) -> tuple[int, ...]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def check_saved_price_bars(path: Path, *, chunk_size: int = 50_000) -> SavedPriceCheck:
    """Check one file in bounded batches. Keep only per-company counts, reasons and latest dates."""
    problem = "Check the saved price file for missing or malformed columns, tickers and dates."
    rows = 0
    counts = Counter()
    last_good, last_bad = {}, {}
    reasons = defaultdict(set)
    numeric = ("open", "high", "low", "close", "volume")
    try:
        before = _version(path)
        with path.open(encoding="utf-8-sig", newline="") as handle:
            header = [s.strip().lower() for s in next(csv.reader(handle, strict=True), ())]
            header = ["adj_close" if s == "adjusted_close" else s for s in header]
            if len(set(header)) != len(header) or not {"date", "ticker", *numeric}.issubset(header):
                raise ValueError(problem)
            handle.seek(0)
            with pd.read_csv(
                handle, header=0, names=header, keep_default_na=False, chunksize=chunk_size,
                dtype={"ticker": str, "date": str},
            ) as chunks:
                for frame in chunks:
                    days = frame["date"]
                    symbols = frame["ticker"].str.strip().str.upper()
                    if (
                        not isinstance(frame.index, pd.RangeIndex)
                        or not symbols.str.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", na=False).all()
                        or not days.str.fullmatch(r"\d{4}-\d{2}-\d{2}", na=False).all()
                        or pd.to_datetime(days, errors="coerce", format="%Y-%m-%d").isna().any()
                    ):
                        raise ValueError(problem)
                    rows += len(frame)
                    for column in numeric:
                        frame[column] = pd.to_numeric(frame[column], errors="coerce")
                    if "adj_close" in frame:
                        supplied = frame["adj_close"].astype("string").str.strip().ne("")
                        frame["adj_close"] = pd.to_numeric(frame["adj_close"], errors="coerce")
                    issues = daily_bar_issues(frame, adjusted_column="adj_close")
                    if "adj_close" in frame:
                        issues["Adjusted close"] |= supplied & frame["adj_close"].isna()
                    failed = pd.Series(False, index=frame.index)
                    for reason, mask in issues.items():
                        failed |= mask
                        for symbol in symbols[mask].unique():
                            reasons[symbol].add(reason)
                    counts.update(symbols[failed])
                    for target, subset in ((last_good, ~failed), (last_bad, failed)):
                        for symbol, day in days[subset].groupby(symbols[subset]).max().items():
                            target[symbol] = max(day, target.get(symbol, ""))
        after = _version(path)
    except (OSError, ValueError, csv.Error):
        raise ValueError(problem) from None
    if before != after:
        raise ValueError("The saved price file changed during the check. Run it again.")
    if not rows:
        raise ValueError(problem)

    ordered = sorted(counts, key=lambda s: (last_bad[s] >= last_good.get(s, ""), last_bad[s]), reverse=True)
    summary = pd.DataFrame([{
        "Ticker": symbol, "Rows to check": counts[symbol], "Latest flagged date": last_bad[symbol],
        "Latest passing date": last_good.get(symbol, "None"), "Check": ", ".join(sorted(reasons[symbol])),
    } for symbol in ordered])
    return SavedPriceCheck(
        rows, sum(counts.values()), len(reasons),
        sum(last_bad[s] >= last_good.get(s, "") for s in counts), summary,
    )
