"""Private, opt-in SPY and QQQ comparisons. Never update the canonical price archive."""

import csv
from datetime import datetime, time, timezone
import fcntl
from hashlib import sha256
from io import StringIO
import math
import os
import re
from zoneinfo import ZoneInfo

from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_profile import positions_enabled
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_company_prices import completed_regular_session, fetch_benchmark_prices, price_source_url
from src.personal_refresh_store import _file_revision
from src.personal_research_list import _json, _list_directory, _publish_private_file
from src.sec_association_receipt import _json_object
from src.source_request_status import source_request_message


_VENUES = {
    "SPY": {("PCX", "NYSEArca"), ("PCX", "NYSE Arca")},
    "QQQ": {("NMS", "NasdaqGS"), ("NGM", "NasdaqGM"), ("NMS", "Nasdaq"), ("NGM", "Nasdaq")},
}
_ET = ZoneInfo("America/New_York")
_LIMIT = 35
_MAX_BYTES = 16384
_ERRORS = (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError, RecursionError)


def _now():
    return datetime.now(timezone.utc)


def _history_url(ticker):
    return f"https://stockanalysis.com/etf/{ticker.lower()}/history/"


def _check_series(series, observed, today, proof):
    if not isinstance(series, list) or not 2 <= len(series) <= 400:
        raise ValueError("Require at least two completed prices")
    previous = None
    for item in series:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("Invalid price")
        day, close = _iso_date(item[0]), item[1]
        if (not day or day.weekday() >= 5 or (previous and day <= previous)
                or type(close) not in (int, float) or not 1e-20 <= close <= 1e20):
            raise ValueError("Invalid session date or price")
        previous = day
    market = observed.astimezone(_ET)
    if previous > market.date() or not 0 <= (today - previous).days <= CURRENT_MAX_AGE_DAYS:
        raise ValueError("Future or stale history")
    if previous == market.date():
        if proof is None:  # External daily history is eligible only after the regular close.
            if market.time() < time(16):
                raise ValueError("Incomplete day")
        else:
            end = completed_regular_session(proof, _ET, observed)
            if (not end or end.date() != previous or type(proof.get("price")) not in (float, int)
                    or not math.isclose(proof["price"], close, rel_tol=1e-7, abs_tol=1e-6)):
                raise ValueError("Incomplete Yahoo session")


def _validate(record, ticker, source, today):
    fields = {"schema", "source", "ticker", "source_url", "observed_at", "digest", "closes"}
    if source == "yahoo":
        fields.update(("venue", "last_split", "session"))
    observed = _utc_timestamp(record["observed_at"])
    if (set(record) != fields or record["schema"] != "local-usd-etf-v1" or record["ticker"] != ticker
            or record["source"] != source or not observed or observed > _now()
            or not re.fullmatch("[0-9a-f]{64}", record["digest"])):
        raise ValueError("Invalid benchmark scope")
    if source == "yahoo":
        if (record["source_url"] != price_source_url(ticker) or tuple(record["venue"]) not in _VENUES[ticker]
                or not isinstance(record["session"], dict)):
            raise ValueError("Unverified Yahoo source")
    elif record["source_url"] not in {_history_url(ticker) + suffix for suffix in ("", "?p=daily", "?page=1&period=daily")}:
        raise ValueError("Wrong historical source")
    _check_series(record["closes"], observed, today, record.get("session"))
    split = record.get("last_split")
    if split is not None and (not _iso_date(split) or split > record["closes"][0][0]):
        raise ValueError("Split inside benchmark window")


def _filename(ticker, source):
    return f"local.benchmark.{ticker}.{source}.json"


def _read(fd, ticker, source, today):
    name = _filename(ticker, source)
    revision = _file_revision(fd, name, _MAX_BYTES) if fd is not None else None
    if revision is None:
        return None
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
            raise ValueError("Benchmark changed during read")
        raw = stream.read(_MAX_BYTES + 1)
    record = _json_object(raw, "Invalid benchmark file")
    if len(raw) > _MAX_BYTES or record.pop("sha256", None) != sha256(_json(record)).hexdigest():
        raise ValueError("Invalid benchmark digest")
    _validate(record, ticker, source, today)
    if len(record["closes"]) > _LIMIT:
        raise ValueError("Oversized benchmark history")
    return record


def _save(record, project_root, today):
    ticker, source = record["ticker"], record["source"]
    _validate(record, ticker, source, today)
    record["closes"] = record["closes"][-_LIMIT:]
    raw = _json(dict(record, sha256=sha256(_json(record)).hexdigest()))
    if len(raw) > _MAX_BYTES:
        raise ValueError("Oversized benchmark")
    with _list_directory(project_root, create=True) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        name = _filename(ticker, source)
        _file_revision(fd, name, _MAX_BYTES)
        try:
            prior = _read(fd, ticker, source, today)
        except _ERRORS:
            prior = None
        if prior and (record["closes"][-1][0] < prior["closes"][-1][0]
                      or record["observed_at"] < prior["observed_at"]):
            raise ValueError("Newer check already retained")
        _publish_private_file(fd, name, raw)


def import_benchmark_csv(ticker, raw, *, source_url, profile_key, project_root, today):
    """Keep externally sourced closes distinct. Never infer a provider verification from an import."""
    if (not positions_enabled(profile_key) or ticker not in _VENUES or not isinstance(raw, bytes)
            or len(raw) > 65536):
        raise ValueError("Invalid benchmark import")
    series = []
    try:
        rows = csv.reader(StringIO(raw.decode("utf-8-sig")), strict=True)
        if next(rows, None) != ["ticker", "date", "close"]:
            raise ValueError("Expected ticker,date,close")
        for symbol, day, price in rows:
            if symbol != ticker or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", price):
                raise ValueError("Invalid ticker or close")
            series.append([day, float(price)])
    except csv.Error as exc:
        raise ValueError("Invalid daily history file") from exc
    _save(dict(schema="local-usd-etf-v1", ticker=ticker, source="external", source_url=source_url,
               observed_at=_now().strftime("%Y-%m-%dT%H:%M:%SZ"), digest=sha256(raw).hexdigest(),
               closes=series), project_root, today)


def refresh_benchmarks(*, profile_key, project_root, today, fetcher=None):
    """An explicit check never sends holdings. A rejected series cannot age forward the previous one."""
    if not positions_enabled(profile_key):
        raise ValueError("Local research required")
    failures = {}
    paused = False
    for ticker in _VENUES:
        if paused:
            failures[ticker] = "Deferred after Yahoo limited access."
            continue
        try:
            view = fetch_benchmark_prices(ticker, observed_at=_now(), fetcher=fetcher)
            if view["status"] != "inspection_only":
                paused = view.get("transport_status") in ("rate_limited", "access_denied")
                failures[ticker] = source_request_message("Yahoo", view.get("transport_status")) or "Quote unavailable."
                continue
            if (view["ticker"] != ticker or view["instrument_type"] != "ETF" or view["currency"] != "USD"
                    or view["provider_symbol"] != ticker or view["exchange_timezone"] != _ET.key
                    or view["adjustment_basis"] != "provider_close_adjustment_basis_unverified"
                    or view["commercial_eligible"] is not False):
                raise ValueError("Unverified ETF")
            last_split = max((event["date"] for event in view["splits"]), default=None)
            series = [[bar["date"], bar["close"]] for bar in view["bars"] if not last_split or bar["date"] >= last_split]
            _save(dict(schema="local-usd-etf-v1", ticker=ticker, source="yahoo", source_url=view["source_url"],
                       observed_at=view["observed_at"], digest=view["payload_sha256"], closes=series,
                       venue=[view["exchange_code"], view["full_exchange_name"]], last_split=last_split,
                       session=view.get("completed_regular_session", {})), project_root, today)
        except _ERRORS:
            failures[ticker] = "Could not verify or save a recent history."
    return failures


def _selected(profile_key, project_root, today):
    ready = {}
    if not positions_enabled(profile_key):
        return ready
    with _list_directory(project_root) as fd:
        if fd is None:
            return ready
        fcntl.flock(fd, fcntl.LOCK_SH)
        for ticker in _VENUES:
            for source in ("yahoo", "external"):
                try:
                    record = _read(fd, ticker, source, today)
                except _ERRORS:
                    continue
                # Prefer Yahoo for equal closing dates. Never splice two sources together.
                if record and (ticker not in ready or record["closes"][-1][0] > ready[ticker]["closes"][-1][0]):
                    ready[ticker] = record
    return ready


def _series(records):
    return {ticker: tuple((day, float(price)) for day, price in row["closes"]) for ticker, row in records.items()}


def load_benchmarks(*, profile_key, project_root, today):
    """Return whole chronological series only. Reading makes no requests or writes."""
    return benchmark_review(profile_key=profile_key, project_root=project_root, today=today)[0]


def benchmark_review(*, profile_key, project_root, today):
    """Keep the source of each history attached to the same read used for calculations."""
    try:
        records = _selected(profile_key, project_root, today)
    except _ERRORS:
        return {}, ()
    sources = []
    for ticker, row in records.items():
        label = "Yahoo" if row["source"] == "yahoo" else "Stock Analysis external import"
        sources.append(f"{ticker} · {label} · {row['closes'][0][0]} to {row['closes'][-1][0]} · {row['source_url']}")
    return _series(records), tuple(sources)


def _render_import(st, scope):
    if not st.checkbox("Import an external daily history", key="benchmark-import"):
        return
    ticker = st.selectbox("Fund", tuple(_VENUES), key="benchmark-import-ticker")
    url = _history_url(ticker)
    st.caption(f"Use [{ticker} daily history]({url}) from Stock Analysis. Include only completed USD closes "
               "after the last split, oldest first. Use ticker,date,close with dates in YYYY-MM-DD format. "
               "The newest series is used. Yahoo takes precedence on matching dates.")
    upload = st.file_uploader("Daily history CSV", type=["csv"], key="benchmark-csv-" + ticker, max_upload_size=1)
    if st.button("Save external history", key="save-benchmark-import", disabled=upload is None):
        try:
            import_benchmark_csv(ticker, upload.getvalue(), source_url=url, **scope)
        except _ERRORS:
            st.warning("Could not save this history. Check the ticker, dates and prices, and use a recent file under 64 KB.")
        else:
            st.caption(f"{ticker} · External history saved separately on this Mac.")


def render_benchmarks(st, *, profile_key, project_root, today):
    if not positions_enabled(profile_key):
        return {}
    scope = dict(profile_key=profile_key, project_root=project_root, today=today)
    with st.expander("Benchmark prices · SPY and QQQ", expanded=False):
        st.caption("Completed USD closes only. Dividends are excluded. Checks send only the two fund symbols to Yahoo.")
        if st.button("Refresh SPY and QQQ", key="holdings-refresh-benchmarks"):
            with st.spinner("Checking benchmark closes…"):
                failures = refresh_benchmarks(**scope)
            for ticker, reason in failures.items():
                st.warning(f"{ticker} · {reason} Any usable saved series keeps its original date.")
        _render_import(st, scope)
        try:
            records = _selected(**scope)
        except _ERRORS:
            st.warning("The private benchmark folder could not be verified.")
            return {}
        for ticker in _VENUES:
            row = records.get(ticker)
            if row:
                label = "Yahoo" if row["source"] == "yahoo" else "External history import"
                st.caption(f"{ticker} · [{label}]({row['source_url']}) · {row['closes'][0][0]} to "
                           f"{row['closes'][-1][0]} · Received {row['observed_at']}")
            else:
                st.caption(f"{ticker} · No usable recent history. Refresh to compare.")
    external = [ticker for ticker, row in records.items() if row["source"] == "external"]
    if external:
        st.caption(f"{', '.join(external)} · External history import. Prices and split adjustments are unverified.")
    return _series(records)
