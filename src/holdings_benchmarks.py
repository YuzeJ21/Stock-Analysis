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
from src.personal_refresh_store import CLOSE_HISTORY_LIMIT, _file_revision
from src.personal_research_list import _json, _list_directory, _publish_private_file
from src.sec_association_receipt import _json_object
from src.source_request_status import source_request_message


_VENUES = {
    "SPY": {("PCX", "NYSEArca"), ("PCX", "NYSE Arca")},
    "QQQ": {("NMS", "NasdaqGS"), ("NGM", "NasdaqGM"), ("NMS", "Nasdaq"), ("NGM", "Nasdaq")},
}
BENCHMARK_TICKERS = tuple(_VENUES)
_ET = ZoneInfo("America/New_York")
_MAX_BYTES = 16384
_ERRORS = (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError, RecursionError)
RESTORE_HISTORY = "Could not verify the saved Yahoo history. Restore a verified copy before comparing."


class _UnreadableHistory(ValueError):
    """A fresh response cannot establish which split restrictions were lost."""


def _now():
    return datetime.now(timezone.utc)


def _history_url(ticker):
    return f"https://stockanalysis.com/etf/{ticker.lower()}/history/"


def _check_series(series, observed, today, proof, *, split=None):
    # A verified split remains a restriction even before two new closes exist.
    if not isinstance(series, list) or len(series) > 400 or (len(series) < 2 and not split):
        raise ValueError("Require at least two completed prices")
    if not series:
        return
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
    if previous > market.date() or (today is not None and not 0 <= (today - previous).days <= CURRENT_MAX_AGE_DAYS):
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
    split = record.get("last_split")
    if split is not None and (not _iso_date(split) or _iso_date(split) > observed.astimezone(_ET).date()):
        raise ValueError("Invalid split boundary")
    _check_series(record["closes"], observed, today, record.get("session"), split=split)
    if split and record["closes"] and split > record["closes"][0][0]:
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
    if len(record["closes"]) > CLOSE_HISTORY_LIMIT:
        raise ValueError("Oversized benchmark history")
    return record


def verify_benchmark_histories(*, profile_key, project_root):
    """Read all saved sources, including expired and split-only records. Missing histories are optional."""
    if not positions_enabled(profile_key):
        raise ValueError("Local research required")
    try:
        with _list_directory(project_root) as fd:
            if fd is None:
                return 0
            fcntl.flock(fd, fcntl.LOCK_SH)
            return sum(_read(fd, ticker, source, today=None) is not None
                       for ticker in BENCHMARK_TICKERS for source in ("yahoo", "external"))
    except _ERRORS:
        raise ValueError("Saved benchmark history could not be verified") from None


def _save(record, project_root, today):
    ticker, source = record["ticker"], record["source"]
    _validate(record, ticker, source, today)
    record["closes"] = record["closes"][-CLOSE_HISTORY_LIMIT:]
    with _list_directory(project_root, create=True) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        name = _filename(ticker, source)
        if source == "external":
            _file_revision(fd, name, _MAX_BYTES)
        try:
            # An expired price cannot qualify for comparison, but its split still applies.
            prior = _read(fd, ticker, source, today=None)
        except _ERRORS:
            if source == "yahoo":
                raise _UnreadableHistory(RESTORE_HISTORY) from None
            prior = None
        if prior:
            if record["observed_at"] < prior["observed_at"]:
                raise ValueError("Newer check already retained")
            boundary = prior.get("last_split")
            if boundary and boundary > (record.get("last_split") or ""):
                record["last_split"] = boundary
                record["closes"] = [row for row in record["closes"] if row[0] >= boundary]
            # A newly disclosed split invalidates the older basis even when
            # the newest response cannot yet verify the split-day close.
            new_split = (record.get("last_split") or "") > (boundary or "")
            if prior["closes"] and not new_split and (
                    not record["closes"] or record["closes"][-1][0] < prior["closes"][-1][0]):
                raise ValueError("Newer close already retained")
        raw = _json(dict(record, sha256=sha256(_json(record)).hexdigest()))
        if len(raw) > _MAX_BYTES:
            raise ValueError("Oversized benchmark")
        _publish_private_file(fd, name, raw)
    return record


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


def refresh_benchmarks(*, profile_key, project_root, today, fetcher=None, tickers=BENCHMARK_TICKERS,
                       provider_paused=False):
    """An explicit check never sends holdings. A rejected series cannot age forward the previous one."""
    if not positions_enabled(profile_key):
        raise ValueError("Local research required")
    if not isinstance(tickers, tuple) or not tickers or tickers != tuple(t for t in BENCHMARK_TICKERS if t in tickers):
        raise ValueError("Select SPY, QQQ or both")
    failures = {}
    paused = provider_paused
    for ticker in tickers:
        # Check before spending a provider request. _save checks again while holding the write lock.
        try:
            with _list_directory(project_root) as fd:
                if fd is not None:
                    fcntl.flock(fd, fcntl.LOCK_SH)
                    _read(fd, ticker, "yahoo", today=None)
        except _ERRORS:
            failures[ticker] = RESTORE_HISTORY
            continue
        if paused:
            failures[ticker] = ("Deferred after the Yahoo interruption." if provider_paused
                                else "Deferred after Yahoo limited access.")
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
            record = dict(schema="local-usd-etf-v1", ticker=ticker, source="yahoo", source_url=view["source_url"],
                          observed_at=view["observed_at"], digest=view["payload_sha256"], closes=series,
                          venue=[view["exchange_code"], view["full_exchange_name"]], last_split=last_split,
                          session=view.get("completed_regular_session", {}))
            saved = _save(record, project_root, today)
            if len(saved["closes"]) < 2:
                failures[ticker] = f"Split on {saved['last_split']}. Waiting for two post-split closes."
        except _UnreadableHistory:
            failures[ticker] = RESTORE_HISTORY
        except _ERRORS:
            failures[ticker] = "Could not verify or save a recent history."
    return failures


def _selected(profile_key, project_root, today, *, replay_end=None):
    ready, limits = {}, {}
    if not positions_enabled(profile_key) or (replay_end is not None and replay_end > today):
        return ready, limits
    cutoff = replay_end.isoformat() if replay_end else None
    with _list_directory(project_root) as fd:
        if fd is None:
            return ready, limits
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _selected_locked(fd, today, cutoff)


def _selected_locked(fd, today, cutoff=None):
    """Select one complete source per fund under the caller's existing profile lock."""
    ready, limits = {}, {}
    for ticker in _VENUES:
        try:
            yahoo = _read(fd, ticker, "yahoo", today=None)
        except _ERRORS:
            limits[ticker] = RESTORE_HISTORY
            continue
        split = (yahoo or {}).get("last_split")
        if split:
            limits[ticker] = f"Yahoo disclosed a split on {split}. Only closes from that date onward qualify."
        try:
            external = _read(fd, ticker, "external", today=None if cutoff else today)
        except _ERRORS:
            external = None
        for record in (yahoo, external):
            if not record:
                continue
            # Apply all known split restrictions even if the fund was refreshed after the stock window.
            closes = [bar for bar in record["closes"] if (not split or bar[0] >= split)
                      and (not cutoff or bar[0] <= cutoff)]
            if len(closes) < 2 or (cutoff and closes[-1][0] != cutoff):
                continue
            if not cutoff and not 0 <= (today - _iso_date(closes[-1][0])).days <= CURRENT_MAX_AGE_DAYS:
                continue
            # Prefer Yahoo for equal closing dates. Never splice two sources together.
            if ticker not in ready or closes[-1][0] > ready[ticker]["closes"][-1][0]:
                ready[ticker] = dict(record, closes=closes)
    return ready, limits


def _series(records):
    return {ticker: tuple((day, float(price)) for day, price in row["closes"]) for ticker, row in records.items()}


def load_benchmarks(*, profile_key, project_root, today):
    """Return whole chronological series only. Reading makes no requests or writes."""
    return benchmark_review(profile_key=profile_key, project_root=project_root, today=today)[0]


def benchmark_review(*, profile_key, project_root, today, replay_end=None):
    """Keep the source of each history attached to the same read used for calculations."""
    try:
        records, limits = _selected(profile_key, project_root, today, replay_end=replay_end)
    except _ERRORS:
        return {}, ()
    sources = []
    for ticker, row in records.items():
        label = "Yahoo" if row["source"] == "yahoo" else "Stock Analysis external import"
        observed = f" · observed {row['observed_at']}" if replay_end else ""
        sources.append(f"{ticker} · {label} · {row['closes'][0][0]} to {row['closes'][-1][0]}{observed} · {row['source_url']}")
    sources.extend(f"{ticker} · {note}" for ticker, note in limits.items())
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
            records, limits = _selected(**scope)
        except _ERRORS:
            st.warning("The private benchmark folder could not be verified.")
            return {}
        for ticker in _VENUES:
            row = records.get(ticker)
            if ticker in limits:
                st.caption(f"{ticker} · {limits[ticker]}")
            if row:
                label = "Yahoo" if row["source"] == "yahoo" else "External history import"
                st.caption(f"{ticker} · [{label}]({row['source_url']}) · {row['closes'][0][0]} to "
                           f"{row['closes'][-1][0]} · Received {row['observed_at']}")
            elif limits.get(ticker) != RESTORE_HISTORY:
                st.caption(f"{ticker} · No usable recent history. Refresh to compare.")
    external = [ticker for ticker, row in records.items() if row["source"] == "external"]
    if external:
        st.caption(f"{', '.join(external)} · External history import. Prices and split adjustments are unverified.")
    return _series(records)
