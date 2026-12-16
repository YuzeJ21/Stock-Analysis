"""Read-only pairwise return comparisons over one dated window of saved adjusted prices."""

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

from src.price_import_rows import valid_daily_bar_mask
from src.saved_price_quality import _version


MAX_SYMBOLS = 10
INTERVALS = 60
MIN_MATCHES = 20
_FIELDS = ("open", "high", "low", "close", "adj_close", "volume")


@dataclass(frozen=True)
class SavedReturnComparison:
    pairs: pd.DataFrame
    closes: pd.DataFrame


def _price_window(path: Path, tickers: list[str], through: date) -> pd.DataFrame:
    """Scan once, retaining at most 61 observation dates for the selected symbols."""
    selected = set(tickers)
    window: dict[str, dict[str, dict[str, str]]] = {}
    try:
        if not path.is_file() or path.resolve() != path:
            raise ValueError
        before = _version(path)
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            header = [s.strip().lower() for s in next(reader, ())]
            header = ["adj_close" if s == "adjusted_close" else s for s in header]
            if len(set(header)) != len(header) or not {"ticker", "date", *_FIELDS}.issubset(header):
                raise ValueError
            symbol_index = header.index("ticker")
            for values in reader:
                if not values:
                    continue
                if len(values) != len(header):
                    raise ValueError
                symbol = values[symbol_index].strip().upper()
                if symbol not in selected:
                    continue
                row = dict(zip(header, values, strict=True))
                day = date.fromisoformat(row["date"])
                if day.isoformat() != row["date"]:
                    raise ValueError
                if day > through:
                    continue
                daily = window.setdefault(row["date"], {})
                # Any duplicate invalidates the whole symbol/date, including identical repeats.
                daily[symbol] = {**row, "ticker": symbol, "adj_close": "" if symbol in daily else row["adj_close"]}
                if len(window) > INTERVALS + 1:
                    del window[min(window)]
        changed = before != _version(path)
    except (OSError, ValueError, RuntimeError, csv.Error):
        raise ValueError("Check the saved price file, dates and columns, including adjusted close.") from None
    if changed:
        raise ValueError("The saved price file changed during the comparison. Try again.")
    if not window:
        raise ValueError("No saved prices were found through this date for the selected tickers.")

    frame = pd.DataFrame([row for daily in window.values() for row in daily.values()])
    for name in _FIELDS:
        frame[name] = pd.to_numeric(frame[name], errors="coerce")
    valid = valid_daily_bar_mask(frame, adjusted_column="adj_close") & frame["adj_close"].notna()
    return frame.loc[valid].pivot(index="date", columns="ticker", values="adj_close").reindex(
        index=sorted(window), columns=tickers,
    )


def compare_saved_returns(path: Path, tickers: list[str], *, through: date) -> SavedReturnComparison:
    """Use matching start and end dates, without filling gaps or borrowing raw closes."""
    if not 2 <= len(tickers) <= MAX_SYMBOLS or len(set(tickers)) != len(tickers) or not all(
        re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,19}", ticker) for ticker in tickers
    ):
        raise ValueError(f"Choose 2 to {MAX_SYMBOLS} distinct saved tickers.")
    if through >= datetime.now(timezone.utc).date():
        raise ValueError("Choose an observation date before today in UTC.")
    closes = _price_window(path, tickers, through)
    returns = closes.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan)
    pairs = []
    for left, right in combinations(tickers, 2):
        matched = returns[[left, right]].dropna()
        value = None
        if matched.empty:
            coverage = "Missing matching intervals"
        elif len(matched) < MIN_MATCHES:
            coverage = f"Need {MIN_MATCHES} matches"
        elif ((matched.max() - matched.min()) <= 8 * np.finfo(float).eps).any():
            coverage = "Insufficient return variation"
        else:
            with np.errstate(over="ignore", invalid="ignore"):
                coefficient = matched[left].corr(matched[right])
            value = float(coefficient) if np.isfinite(coefficient) else None
            coverage = "Calculated" if value is not None else "Unusable return range"
        pairs.append({
            "Pair": f"{left} / {right}", "Correlation": value, "Matched": len(matched),
            "Both fell": int(matched.lt(0).all(axis=1).sum()) if not matched.empty else None,
            "First return": matched.index[0] if not matched.empty else None,
            "Last return": matched.index[-1] if not matched.empty else None, "Coverage": coverage,
        })
    return SavedReturnComparison(pd.DataFrame(pairs), closes)
