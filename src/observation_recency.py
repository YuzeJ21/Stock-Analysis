"""Read-only evaluation of local market-observation recency."""

from __future__ import annotations

import csv
import math
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime
from functools import lru_cache
from numbers import Number
from pathlib import Path
from typing import Callable, Iterable, Mapping


CURRENT_MAX_AGE_DAYS = 7
_BENCHMARK_TICKERS = ("SPY", "QQQ")
# Date-only projections have already selected their observations. Price rows
# retain the close, including a missing cell in a CSV that declares the column.
_Observation = tuple[object, object] | tuple[object, object, object]


@dataclass(frozen=True)
class ObservationRecency:
    scope: str
    through_date: str
    age_days: int | None
    state: str
    message: str
    excluded_date_count: int = 0


@dataclass(frozen=True)
class ObservationRecencySet:
    selected_ticker: ObservationRecency
    profile_price_lane: ObservationRecency
    benchmarks: tuple[ObservationRecency, ...]
    policy_days: int
    source_path: str
    as_of: str


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or len(value) != 10 or value[4] != "-" or value[7] != "-":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def parse_source_date(value: object) -> date | None:
    """Read the date stamp used for profile readiness, including ISO timestamps."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def _result(scope: str, latest: date | None, excluded: int, as_of: date) -> ObservationRecency:
    if latest is None:
        return ObservationRecency(
            scope,
            "",
            None,
            "unavailable",
            "No current-market interpretation",
            excluded,
        )

    age_days = (as_of - latest).days
    state = "current" if age_days <= CURRENT_MAX_AGE_DAYS else "stale_review_only"
    message = (
        "Observation is within the seven-calendar-day local review policy."
        if state == "current"
        else "Historical context only; do not use for a current-market interpretation."
    )
    return ObservationRecency(scope, latest.isoformat(), age_days, state, message, excluded)


def _normalize_ticker(value: object) -> str:
    return value.strip().upper() if isinstance(value, str) else ""


def _usable_close(value: object) -> bool:
    if isinstance(value, str):
        # float() accepts Python numeric separators that CSV price parsing rejects.
        if "_" in value:
            return False
    elif isinstance(value, bool) or not isinstance(value, Number):
        return False
    try:
        close = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return close > 0 and math.isfinite(close)


def _evaluate_observations(
    rows: Iterable[_Observation],
    *,
    selected_ticker: str,
    benchmark_tickers: tuple[str, ...],
    as_of: date,
    source_path: str,
    parse_observation_date: Callable[[object], date | None] = _parse_date,
) -> ObservationRecencySet:
    selected_scope = _normalize_ticker(selected_ticker)
    benchmark_scopes = tuple(_normalize_ticker(ticker) for ticker in benchmark_tickers)
    profile_latest: date | None = None
    profile_excluded = 0
    scope_latest: dict[str, date | None] = dict.fromkeys((selected_scope, *benchmark_scopes))
    scope_excluded = dict.fromkeys(scope_latest, 0)

    for row in rows:
        # Monitor also records the raw source date, even for excluded quotes.
        observation_date = parse_observation_date(row[1])
        ticker = _normalize_ticker(row[0])
        if not ticker:
            profile_excluded += 1
            continue

        if (
            observation_date is None
            or observation_date > as_of
            or (len(row) == 3 and not _usable_close(row[2]))
        ):
            profile_excluded += 1
            if ticker in scope_excluded:
                scope_excluded[ticker] += 1
            continue
        if profile_latest is None or observation_date > profile_latest:
            profile_latest = observation_date
        if ticker in scope_latest:
            latest = scope_latest[ticker]
            if latest is None or observation_date > latest:
                scope_latest[ticker] = observation_date

    return ObservationRecencySet(
        selected_ticker=_result(selected_scope, scope_latest[selected_scope], scope_excluded[selected_scope], as_of),
        profile_price_lane=_result("profile_price_lane", profile_latest, profile_excluded, as_of),
        benchmarks=tuple(
            _result(scope, scope_latest[scope], scope_excluded[scope], as_of)
            for scope in benchmark_scopes
        ),
        policy_days=CURRENT_MAX_AGE_DAYS,
        source_path=source_path,
        as_of=as_of.isoformat(),
    )


def evaluate_observation_rows(
    rows: Iterable[Mapping[str, object]],
    *,
    selected_ticker: str,
    benchmark_tickers: tuple[str, ...] = _BENCHMARK_TICKERS,
    as_of: date,
    source_path: str = "",
) -> ObservationRecencySet:
    """Evaluate date-only projections or price rows with a positive finite close."""
    return _evaluate_observations(
        (
            (row.get("ticker"), row.get("date"), row["close"])
            if "close" in row else (row.get("ticker"), row.get("date"))
            for row in rows
        ),
        selected_ticker=selected_ticker,
        benchmark_tickers=benchmark_tickers,
        as_of=as_of,
        source_path=source_path,
    )


def _csv_observations(handle: Iterable[str], *, require_close: bool = False) -> Iterable[_Observation]:
    reader = csv.reader(handle)
    # Use the last occurrence of a column and skip blank records, as DictReader does.
    header = next(reader, ())
    columns = {name: index for index, name in enumerate(header)}
    ticker_column = columns.get("ticker", -1)
    date_column = columns.get("date", -1)
    close_column = columns.get("close")
    if require_close and any(header.count(name) != 1 for name in ("ticker", "date", "close")):
        # Keep the raw date for snapshot checks without counting an ambiguous price.
        close_column = None
    for row in reader:
        if row:
            ticker = row[ticker_column] if 0 <= ticker_column < len(row) else None
            day = row[date_column] if 0 <= date_column < len(row) else None
            if close_column is None and not require_close:
                yield ticker, day
            else:
                yield ticker, day, row[close_column] if close_column is not None and close_column < len(row) else None


def load_observation_recency(
    prices_path: Path,
    *,
    selected_ticker: str,
    benchmark_tickers: tuple[str, ...] = _BENCHMARK_TICKERS,
    as_of: date,
    saved_universe: bool = False,
) -> ObservationRecencySet:
    """Load one selected CSV read-only, failing closed when it cannot be read."""
    if saved_universe:
        return _load_saved_universe_prices(prices_path, as_of, selected_ticker, benchmark_tickers)[1]
    source_path = str(prices_path)
    try:
        with prices_path.open("r", encoding="utf-8", newline="") as handle:
            return _evaluate_observations(
                _csv_observations(handle),
                # Dates repeat across tickers. Keep the cache local to this scan.
                parse_observation_date=lru_cache(maxsize=4096)(_parse_date),
                selected_ticker=selected_ticker,
                benchmark_tickers=benchmark_tickers,
                as_of=as_of,
                source_path=source_path,
            )
    except (OSError, UnicodeError, csv.Error):
        return _evaluate_observations(
            (),
            selected_ticker=selected_ticker,
            benchmark_tickers=benchmark_tickers,
            as_of=as_of,
            source_path=source_path,
        )


def load_monitor_price_evidence(
    prices_path: Path, *, as_of: date, saved_universe: bool = False,
) -> tuple[str, ObservationRecencySet]:
    """Read the profile source date and market recency from the same price rows."""
    if saved_universe:
        return _load_saved_universe_prices(prices_path, as_of, "", _BENCHMARK_TICKERS)
    return _load_price_evidence(prices_path, as_of=as_of, scopes=_BENCHMARK_TICKERS, require_close=False)


def _load_price_evidence(
    prices_path: Path, *, as_of: date, scopes: tuple[str, ...], require_close: bool,
    selected_ticker: str = "",
) -> tuple[str, ObservationRecencySet]:
    latest_source_date: date | None = None

    @lru_cache(maxsize=4096)
    def parse_dates(value: object) -> tuple[date | None, date | None]:
        # The CSV fields are strings or None. Repeated trading dates share the same parse.
        strict_date = _parse_date(value)
        source_date = strict_date or parse_source_date(value)
        eligible_source_date = source_date if source_date is not None and source_date <= as_of else None
        return strict_date, eligible_source_date

    def collect_source_date(value: object) -> date | None:
        nonlocal latest_source_date
        strict_date, source_date = parse_dates(value)
        if source_date is not None and (latest_source_date is None or source_date > latest_source_date):
            latest_source_date = source_date
        return strict_date

    options = dict(
        selected_ticker=selected_ticker, benchmark_tickers=scopes,
        as_of=as_of, source_path=str(prices_path),
    )
    try:
        with prices_path.open("r", encoding="utf-8", newline="") as handle:
            recency = _evaluate_observations(
                _csv_observations(handle, require_close=require_close), parse_observation_date=collect_source_date, **options,
            )
    except (OSError, UnicodeError, csv.Error):
        return "", _evaluate_observations((), **options)
    source_date = latest_source_date.isoformat() if latest_source_date is not None else ""
    return source_date, recency


def tracked_price_symbols(path: Path, tickers: Iterable[str] | None = None) -> tuple[str, ...]:
    """Read the unique ticker population from one saved readiness CSV."""
    selected = {_normalize_ticker(ticker) for ticker in tickers} if tickers is not None else None
    symbols: set[str] = set()
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if (reader.fieldnames or []).count("ticker") != 1:
                return ()
            for row in reader:
                ticker = _normalize_ticker(row["ticker"])
                if not ticker or None in row or ticker in symbols:
                    return ()
                symbols.add(ticker)
    except (OSError, UnicodeError, csv.Error):
        return ()
    return tuple(sorted(symbols if selected is None else symbols & selected))


def _load_saved_universe_prices(
    prices_path: Path, as_of: date, selected_ticker: str, benchmarks: tuple[str, ...],
) -> tuple[str, ObservationRecencySet]:
    """Check every saved issuer in one pass, keeping benchmark and company evidence independent."""
    symbols = tracked_price_symbols(prices_path.parent / "reports/ticker_readiness_report.csv")
    source_date, recency = _load_price_evidence(
        prices_path, as_of=as_of, scopes=benchmarks + symbols, require_close=True, selected_ticker=selected_ticker,
    )
    tracked = recency.benchmarks[len(benchmarks):]
    latest = max((row.through_date for row in tracked), default="")
    lane = _result("profile_price_lane", _parse_date(latest), recency.profile_price_lane.excluded_date_count, as_of)
    counts = Counter(row.state for row in tracked)
    if 0 < counts["current"] < len(tracked):
        lane = replace(
            lane, state="partial",
            message=(
                f"{counts['current']}/{len(tracked)} tracked tickers have a close within {recency.policy_days} days. "
                f"{counts['stale_review_only']} older · {counts['unavailable']} unavailable."
            ),
        )
    return source_date, replace(recency, profile_price_lane=lane, benchmarks=recency.benchmarks[:len(benchmarks)])


def load_price_recency_coverage(
    data_dir: Path, *, as_of: date, tickers: Iterable[str] | None = None,
) -> tuple[str, dict[str, int | str | None]]:
    """Return the profile source date and scoped counts from one price CSV pass."""
    symbols = tracked_price_symbols(data_dir / "reports/ticker_readiness_report.csv", tickers)
    source_date, recency = _load_price_evidence(
        data_dir / "prices.csv", as_of=as_of, scopes=symbols, require_close=True,
    )
    rows = recency.benchmarks
    counts = Counter(row.state for row in rows)
    return source_date, {
        "status": "available" if rows else "unavailable",
        "as_of": recency.as_of,
        "policy_days": recency.policy_days,
        "total": len(rows) or None,
        "current": counts["current"] if rows else None,
        "older": counts["stale_review_only"] if rows else None,
        "unavailable": counts["unavailable"] if rows else None,
        "latest_usable_date": max((row.through_date for row in rows), default=""),
    }
