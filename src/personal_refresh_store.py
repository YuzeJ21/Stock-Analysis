"""Private Monitor observations, independent of reviewed research and price history."""

import fcntl
import gzip
import os
import stat
import zlib
from datetime import datetime, timezone
from hashlib import sha256

from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_company_identity import _mode_reason, match_current_price_listing, validated_sec_company_profile
from src.online_filing_context import MAX_NORMALIZED_BYTES, validated_filing_inventory
from src.personal_research_list import (
    MAX_TRACKED_ISSUERS, _json, _list_directory, _monitor_cache_name, _publish_private_file, _read_list, _require_local,
)
from src.sec_association_receipt import _json_object


_HISTORY_LIMIT = 40
_MAX_BYTES = MAX_TRACKED_ISSUERS * (MAX_NORMALIZED_BYTES + 128 * 1024)
_SCHEMA = "personal-monitor-v1"
_TIME_FIELDS = ("last_attempt_at", "filing_attempt_at", "price_attempt_at", "filing_success_at", "price_success_at")
_MESSAGE_FIELDS = ("filing_message", "price_message")
_STATES = {"checked", "unavailable", "not_attempted"}


class RefreshConflict(ValueError):
    """A concurrent change invalidated the list or the previous refresh."""


def quote_evidence(profile, prices):
    """Retain listing proof and only the latest completed closes after the last disclosed split."""
    fields = ("status", "ticker", "provider_symbol", "source_id", "source_url", "instrument_type", "currency",
              "rights_status", "commercial_eligible", "payload_sha256", "observed_at", "last_price_date",
              "exchange_code", "full_exchange_name", "adjustment_basis")
    proof = {field: prices[field] for field in fields}
    since = max((split["date"] for split in prices["splits"]), default="")
    bars = prices["bars"]
    included = [bar for bar in bars[-35:] if bar["date"] >= since] or bars[-1:]
    proof["bars"] = [dict(date=bar["date"], close=bar["close"]) for bar in included]
    return dict(profile=profile, prices=proof)


def _dated_price(quote, now):
    prices = quote["prices"]
    bar = prices["bars"][-1]
    return dict(date=bar["date"], close=bar["close"], observed_at=prices["observed_at"],
                source_url=prices["source_url"], venue=quote["profile"]["exchanges"][0],
                stale=(now.date() - _iso_date(bar["date"])).days > CURRENT_MAX_AGE_DAYS)


def record_attempt(row, previous):
    """Update each provider independently. An earlier success is never itself a new attempt."""
    history = previous.get("_history", [])
    prior = history[-1] if history else {}
    price = row.get("price", {})
    price_status = "unavailable" if row.get("price_attempted_at") else "not_attempted"
    if "date" in price:
        price_status = "stale" if price["stale"] else "checked"
    attempted = row["attempted_at"]
    entry = dict(
        last_attempt_at=attempted,
        filing_status=row["status"], price_status=price_status,
        filing_message=row["message"] if row["status"] != "checked" else None,
        price_message=price.get("message"),
        filing_attempt_at=attempted if row["status"] != "not_attempted" else prior.get("filing_attempt_at"),
        price_attempt_at=row.get("price_attempted_at") or prior.get("price_attempt_at"),
        filing_success_at=row.get("observed_at") or prior.get("filing_success_at"),
        price_success_at=price.get("observed_at") or prior.get("price_success_at"),
    )
    row["_history"] = [*history[1 - _HISTORY_LIMIT:], entry]
    # Keep the last valid proof even across hard failures. Only interrupted checks
    # explicitly approved by the filing/venue logic can expose previous values.
    row["_last_inventory"] = row.get("_filing_inventory") or previous.get("_last_inventory")
    row["_last_quote"] = row.get("_quote") or previous.get("_last_quote")


def _encode(row):
    return dict(ticker=row["ticker"], sec_cik=row["sec_cik"], history=row["_history"],
                inventory=row["_last_inventory"], quote=row["_last_quote"],
                show_prior_filing=bool(row.get("previous_filings")),
                fallback_listing=row["_current_listing"] if row.get("previous_price") else None)


def _validate_history(history, now):
    if not isinstance(history, list) or not 0 < len(history) <= _HISTORY_LIMIT:
        raise ValueError("Invalid Monitor history")
    prior = None
    for entry in history:
        if (not isinstance(entry, dict)
                or set(entry) != {*_TIME_FIELDS, *_MESSAGE_FIELDS, "filing_status", "price_status"}
                or entry["filing_status"] not in _STATES or entry["price_status"] not in _STATES | {"stale"}):
            raise ValueError("Invalid Monitor status")
        for key in _MESSAGE_FIELDS:
            value = entry[key]
            if value is not None and (not isinstance(value, str) or len(value) > 256
                                      or not value.isprintable() or any(c in value for c in "[]<>")):
                raise ValueError("Invalid Monitor message")
        for key in _TIME_FIELDS:
            if entry[key] is not None and not (_utc_timestamp(entry[key]) and _utc_timestamp(entry[key]) <= now):
                raise ValueError("Invalid Monitor time")
        attempted = _utc_timestamp(entry["last_attempt_at"])
        if not attempted or prior and attempted < prior:
            raise ValueError("Invalid Monitor order")
        if ((entry["filing_status"] != "not_attempted" and entry["filing_attempt_at"] != entry["last_attempt_at"])
                or (entry["filing_status"] == "checked" and entry["filing_success_at"] != entry["filing_attempt_at"])
                or (entry["price_status"] != "not_attempted" and not entry["price_attempt_at"])
                or (entry["price_status"] in {"checked", "stale"}
                    and (not entry["price_success_at"] or _utc_timestamp(entry["price_success_at"]) < attempted))):
            raise ValueError("Monitor source timestamps do not match their attempts")
        prior = attempted
    return history[-1]


def _decode(record, issuer, now):
    ticker, cik = issuer.ticker, issuer.sec_cik
    if (set(record) != {"ticker", "sec_cik", "history", "inventory", "quote", "show_prior_filing", "fallback_listing"}
            or (record["ticker"], record["sec_cik"]) != (ticker, cik)
            or type(record["show_prior_filing"]) is not bool):
        raise ValueError("Invalid Monitor issuer")
    entry = _validate_history(record["history"], now)
    inventory = record["inventory"]
    if inventory is not None:
        inventory = validated_filing_inventory(inventory, ticker=ticker, expected_cik=cik,
                                               as_of=now, allow_historical=True)
        if not inventory or inventory["observed_at"] != entry["filing_success_at"]:
            raise ValueError("Invalid Monitor filing evidence")
    quote = record["quote"]
    if quote is not None:
        prices, profile = quote["prices"], quote["profile"]
        if (match_current_price_listing(ticker, cik, prices, profile)["status"] != "matched_current_listing"
                or (entry["price_status"] in {"checked", "stale"}
                    and profile["observed_at"] != entry["filing_attempt_at"])
                or prices["observed_at"] != entry["price_success_at"]
                or _utc_timestamp(profile["observed_at"]) > now or len(prices["bars"]) > 35
                or prices["adjustment_basis"] != "provider_close_adjustment_basis_unverified"):
            raise ValueError("Invalid Monitor quote")
    row = dict(ticker=ticker, sec_cik=cik, attempted_at=entry["last_attempt_at"],
               status=entry["filing_status"], message=entry["filing_message"], observed_at=None, source_url=None,
               filings=[], current_reports=[], current_reports_withheld=0, price=dict(message=entry["price_message"]),
               _last_inventory=inventory, _last_quote=quote, _history=record["history"])
    if row["status"] == "checked":
        row.update(_filing_inventory=inventory, observed_at=inventory["observed_at"],
                   source_url=inventory["source_receipt"]["source_url"])
    elif record["show_prior_filing"]:
        anchors = {key: value for key, value in inventory["latest"].items() if value}
        row["previous_filings"] = dict(anchors=anchors, observed_at=inventory["observed_at"])
    if entry["price_status"] in {"checked", "stale"}:
        row["price"] = _dated_price(quote, now)
    elif record["fallback_listing"] is not None:
        # A prior close needs the latest attempt's independent SEC confirmation.
        listing = validated_sec_company_profile(record["fallback_listing"], cik)
        if (listing is None or listing["observed_at"] != entry["filing_attempt_at"]
                or listing["exchanges"] != quote["profile"]["exchanges"]
                or sum(t.replace(".", "-") == ticker.replace(".", "-") for t in listing["tickers"]) != 1):
            raise ValueError("Invalid Monitor fallback listing")
        row["_current_listing"] = listing
        row["previous_price"] = _dated_price(quote, now)
    return row


def _file_revision(directory, name, maximum):
    try:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= maximum):
        raise ValueError("Invalid private Monitor file")
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def _revision(directory, profile_key, tracked):
    if directory is None or not tracked:
        return None
    current = _read_list(directory, profile_key)
    if not current:
        return None
    if tuple(tracked) != current:
        raise RefreshConflict("Monitor list changed")
    return (_file_revision(directory, f"{profile_key}.json", _MAX_BYTES),
            _file_revision(directory, _monitor_cache_name(profile_key), _MAX_BYTES))


def _require_private(profile_key):
    _require_local(profile_key)
    if _mode_reason("research"):
        raise ValueError("Private Monitor checks require personal research")


def load_refresh(profile_key, tracked, *, project_root, known_revision=None):
    """Return an exact-list revision and its revalidated checks. None means the session is up to date."""
    _require_private(profile_key)
    with _list_directory(project_root) as directory:
        if directory is not None:
            fcntl.flock(directory, fcntl.LOCK_SH)
        revision = _revision(directory, profile_key, tracked)
        if revision == known_revision:
            return revision, None
        if not revision or not revision[1]:
            return revision, []
        descriptor = os.open(_monitor_cache_name(profile_key), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory)
        try:
            with os.fdopen(descriptor, "rb") as stream, gzip.GzipFile(fileobj=stream) as archive:
                info = os.fstat(stream.fileno())
                if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision[1]:
                    raise ValueError("Monitor cache changed while opening")
                raw = archive.read(_MAX_BYTES + 1)
        except (EOFError, zlib.error) as exc:
            raise ValueError("Invalid compressed Monitor cache") from exc
    if len(raw) > _MAX_BYTES:
        raise ValueError("Monitor response too large")
    packet = _json_object(raw, "Invalid Monitor cache")
    try:
        digest = packet.pop("sha256")
        if (set(packet) != {"schema", "profile_key", "rows"} or packet["profile_key"] != profile_key
                or packet["schema"] != _SCHEMA or sha256(_json(packet)).hexdigest() != digest
                or not isinstance(packet["rows"], list) or len(packet["rows"]) != len(tracked)):
            raise ValueError("Invalid Monitor cache scope")
        now = datetime.now(timezone.utc)
        return revision, [_decode(record, issuer, now) for record, issuer in zip(packet["rows"], tracked)]
    except (TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError) as exc:
        raise ValueError("Invalid Monitor cache record") from exc


def save_refresh(profile_key, tracked, results, *, project_root, revision):
    """Never let a slow refresh overwrite a list edit or a concurrent check."""
    _require_private(profile_key)
    if not revision or len(results) != len(tracked):
        raise ValueError("Monitor checks require a persisted tracked list")
    records = [_encode(row) for row in results]
    now = datetime.now(timezone.utc)
    for record, issuer in zip(records, tracked):
        _decode(record, issuer, now)
    packet = dict(schema=_SCHEMA, profile_key=profile_key, rows=records)
    raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest()))
    if len(raw) > _MAX_BYTES:
        raise ValueError("Monitor cache too large")
    packed = gzip.compress(raw, compresslevel=3)
    with _list_directory(project_root) as directory:
        if directory is None:
            raise RefreshConflict("Monitor directory missing")
        fcntl.flock(directory, fcntl.LOCK_EX)
        if revision != _revision(directory, profile_key, tracked):
            raise RefreshConflict("Monitor scope or history changed during refresh")
        _publish_private_file(directory, _monitor_cache_name(profile_key), packed)
        return _revision(directory, profile_key, tracked)
