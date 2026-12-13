"""Daily bar validation shared by price staging and apply."""

from __future__ import annotations

import pandas as pd


def unambiguous_daily_dates(values: pd.Series) -> pd.Series:
    return values.astype("string").str.strip().str.fullmatch(r"(?:\d{4}-\d{2}-\d{2}|\d{8})", na=False)


def daily_bar_issues(frame: pd.DataFrame, *, adjusted_column: str) -> dict[str, pd.Series]:
    """Flag invalid price values separately from inconsistent daily ranges."""
    values = pd.Series(True, index=frame.index)
    for column in ("open", "high", "low", "close"):
        values &= frame[column].gt(0) & frame[column].lt(float("inf"))
    values = values.fillna(False)
    in_range = frame["open"].between(frame["low"], frame["high"]) & frame["close"].between(frame["low"], frame["high"])
    volume = frame["volume"].ge(0) & frame["volume"].lt(float("inf"))
    issues = {
        "Open, high, low or close": ~values,
        "Price range": values & ~in_range.fillna(False),
        "Volume": ~volume.fillna(False),
    }
    if adjusted_column in frame:
        adjusted = frame[adjusted_column]
        issues["Adjusted close"] = adjusted.notna() & ~(adjusted.gt(0) & adjusted.lt(float("inf")))
    return issues


def valid_daily_bar_mask(frame: pd.DataFrame, *, adjusted_column: str) -> pd.Series:
    """Check numeric OHLCV observations without comparing adjusted and raw price levels."""
    mask = pd.Series(True, index=frame.index)
    for invalid in daily_bar_issues(frame, adjusted_column=adjusted_column).values():
        mask &= ~invalid
    return mask
