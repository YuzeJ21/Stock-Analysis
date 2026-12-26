"""Isolated saved Monitor cache. No live source requests or profile modifications."""

from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from urllib.error import HTTPError

import pytest
from streamlit.testing.v1 import AppTest

from src import personal_filing_check as monitor
from src import personal_research_list as tracking
from src import personal_refresh_store
from src.online_company_prices import price_source_url
from test_online_filing_context import _filing
from test_personal_filing_check import (
    AGENT, CLOSE_CHECK_TIME, FICT, OTHER, PROFILE, _filing_check_app, _price_response, response,
)
from test_personal_research_list import search_session


def _track(path, issuer=FICT, profile="local"):
    session = search_session((issuer.ticker, issuer.sec_cik, False))
    return tracking.add_research_issuer(profile, issuer.ticker, issuer.sec_cik, session, project_root=path)


def _open(path, profile="local"):
    app = AppTest.from_function(_filing_check_app)
    app.session_state["test_profile"] = profile
    app.session_state["test_root"] = str(path)
    app.session_state["test_tracked"] = tracking.load_research_list(profile, project_root=path)
    app.run()
    assert not app.exception
    return app


def _refresh(app, action="check"):
    app.button(key=f"personal-sec-filings:local:{action}").click().run()
    assert not app.exception


def _status(app):
    return monitor.latest_refresh_status(app.session_state, "local")[(FICT.ticker, FICT.sec_cik)]


@pytest.fixture(name="sources")
def monitor_sources(tmp_path, monkeypatch):
    class CheckClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return env["now"].astimezone(tz)

    monkeypatch.setattr(personal_refresh_store, "datetime", CheckClock)
    monkeypatch.setattr(monitor, "datetime", CheckClock)
    _track(tmp_path)
    env = dict(calls=[], day=10, outage=None, venue="Nasdaq", now=CLOSE_CHECK_TIME.replace(day=13))

    def fetch_sec(url, contact):
        env["calls"].append(url)
        if env["outage"] == "SEC":
            raise HTTPError(url, 429, "private error", None, None)
        issuer = FICT if url == PROFILE else OTHER
        return response([_filing(accession=f"{issuer.sec_cik}-26-000001")],
                        issuer=issuer, exchanges=(env["venue"],))(url, contact)

    def fetch_price(url):
        env["calls"].append(url)
        if env["outage"] == "Yahoo" and url == price_source_url(FICT.ticker):
            raise HTTPError(url, 503, "private error", None, None)
        symbol = FICT.ticker if url == price_source_url(FICT.ticker) else OTHER.ticker
        if env["outage"] == "other" and symbol == OTHER.ticker:
            raise HTTPError(url, 503, "private error", None, None)
        exchange, venue = env.get("price_venue", ("NMS", "NasdaqGS"))
        raw, endpoint = _price_response(symbol=symbol, exchange=exchange, venue=venue,
                                        close_day=env.get("close_day", env["day"]),
                                        completed_today=env.get("completed_today", True))(url)
        if env.get("split_day"):
            payload = json.loads(raw)
            event_time = CLOSE_CHECK_TIME.replace(day=env["split_day"], hour=15)
            payload["chart"]["result"][0]["events"] = {
                "splits": {"1": {"date": int(event_time.timestamp()), "numerator": 2, "denominator": 1}}}
            raw = json.dumps(payload).encode()
        return raw, endpoint

    original = monitor.check_latest_sec_filings

    def check(tracked, **kw):
        return original(tracked, **kw, observed_at=CLOSE_CHECK_TIME.replace(day=env["day"], hour=env.get("hour", 22)),
                        fetcher=fetch_sec, price_fetcher=fetch_price)

    monkeypatch.setenv("SEC_USER_AGENT", AGENT)
    monkeypatch.setattr(monitor, "check_latest_sec_filings", check)
    return env


def test_refresh_persists_evidence_without_raw_payloads_and_reopens_offline(tmp_path, sources):
    app = _open(tmp_path)
    assert not sources["calls"] and not app.table
    _refresh(app)
    cache = next(tmp_path.rglob("*.monitor.json.gz"))
    assert cache.stat().st_mode & 0o777 == 0o600
    raw = gzip.decompress(cache.read_bytes())
    assert AGENT.encode() not in raw and b"payload_raw" not in raw and b"indicators" not in raw
    sources["now"] = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    reopened = _open(tmp_path)
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]
    assert reopened.table[0].value.iloc[0]["Annual filed"] == "2026-03-01"
    status = _status(reopened)
    assert status["close"] == 11.0 and status["close_date"] == "2026-11-10"
    assert status["currency"] == "USD" and status["price_source"] == "Yahoo"
    assert status["price_url"] == price_source_url("FICT")
    assert status["closes"][-1] == ("2026-11-10", 11)
    assert status["last_split"] is None
    assert status["last_attempt_at"] == status["price_success_at"] == "2026-11-10T22:00:00Z"
    assert status["filing_attempt_at"] == status["filing_success_at"] == status["price_attempt_at"]
    assert status["price_status"] == "stale"
    assert any(b.label == "Retry incomplete checks" for b in reopened.button)
    assert any("Older" in cell for cell in reopened.table[0].value.iloc[0])
    assert any("last check" in node.value.lower() for node in reopened.caption)
    assert any("SEC checks older than 24 hours · FICT" in node.value for node in reopened.caption)


@pytest.mark.parametrize("day, hour, expected", [(17, 23, "checked"), (18, 1, "stale"), (18, 22, "stale")])
def test_utc_close_age_agrees_across_refresh_retry_history_and_reopen(tmp_path, sources, day, hour, expected):
    sources.update(day=day, hour=hour, now=CLOSE_CHECK_TIME.replace(day=day, hour=hour), close_day=10)
    app = _open(tmp_path)
    _refresh(app)
    for view in (app, _open(tmp_path)):
        status = _status(view)
        assert status["original_price_status"] == status["price_status"] == expected
        assert status["price_success_at"] == ("2026-11-17T23:00:00Z" if expected == "checked" else None)
        assert any(button.label == "Retry incomplete checks" for button in view.button) == (expected == "stale")
        view.session_state["monitor-history:local"] = True
        view.run()
        assert not view.exception
        success = "2026-11-17T23:00:00Z" if expected == "checked" else "None"
        assert any("FICT · Yahoo close · Last attempted" in item.value and f"Last verified {success}" in item.value
                   for item in view.caption)
        verified = int(expected == "checked")
        assert any(f"Yahoo close · Collecting · {verified} verified of 1 attempted" in item.value
                   for item in view.caption)
    assert len(sources["calls"]) == 2


def test_older_observation_and_later_outage_preserve_last_success_label(tmp_path, sources):
    _refresh(_open(tmp_path))
    sources.update(day=18, now=CLOSE_CHECK_TIME.replace(day=18), close_day=10)
    _refresh(_open(tmp_path))
    sources.update(day=19, now=CLOSE_CHECK_TIME.replace(day=19), outage="Yahoo")
    _refresh(_open(tmp_path))
    app = _open(tmp_path)
    app.session_state["monitor-history:local"] = True
    app.run()
    assert not app.exception
    assert "Older" in app.table[0].value.iloc[0]["Yahoo close"]
    assert _status(app)["price_success_at"] == "2026-11-10T22:00:00Z"
    assert any("Yahoo close · Last attempted 2026-11-19" in item.value
               and "Last verified 2026-11-10T22:00:00Z" in item.value for item in app.caption)


def test_open_monitor_reassesses_prices_on_rollover_without_mutating_the_attempt(tmp_path, sources):
    sources["now"] = CLOSE_CHECK_TIME.replace(day=17)
    app = _open(tmp_path)
    _refresh(app)
    assert _status(app)["price_status"] == "checked"
    assert not any(b.label == "Retry incomplete checks" for b in app.button)
    cache = next(tmp_path.rglob("*.monitor.json.gz"))
    before = cache.read_bytes()
    sources.update(day=18, now=CLOSE_CHECK_TIME.replace(day=18), calls=[])
    app.run()
    assert not app.exception and _status(app)["price_status"] == "stale"
    assert _status(app)["original_price_status"] == "checked"
    assert "Older" in app.table[0].value.iloc[0]["Yahoo close"]
    assert any("Older Yahoo close" in node.value for node in app.markdown)
    assert any("Older closes · FICT" in node.value for node in app.caption)
    assert app.session_state["personal-sec-filings:local"][1][0]["_history"][-1]["price_status"] == "checked"
    assert not sources["calls"] and cache.read_bytes() == before
    _refresh(app, "retry")
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]
    assert _status(app)["close_date"] == "2026-11-18" and _status(app)["price_status"] == "checked"
    assert not any(b.label == "Retry incomplete checks" for b in app.button)


def test_partial_failure_retains_only_eligible_evidence_and_retries(tmp_path, sources):
    _track(tmp_path, OTHER)
    _refresh(_open(tmp_path))
    sources.update(day=11, outage="Yahoo")
    _refresh(_open(tmp_path))
    failed = _open(tmp_path)
    status = _status(failed)
    assert status["price_status"] == "unavailable" and status["filing_status"] == "checked"
    assert status["filing_success_at"] == status["price_attempt_at"] == "2026-11-11T22:00:00Z"
    assert status["price_success_at"] == "2026-11-10T22:00:00Z"
    assert status["close"] == 11 and "Last verified" in failed.table[0].value.iloc[0]["Yahoo close"]
    assert "temporarily unavailable" in status["price_message"] and "private" not in status["price_message"]
    assert monitor.latest_refresh_status(failed.session_state, "local")[(OTHER.ticker, OTHER.sec_cik)][
        "price_status"] == "not_attempted"
    sources.update(day=12, outage=None, calls=[])
    _refresh(failed, "retry")
    assert _status(failed)["close_date"] == "2026-11-12"
    assert len(sources["calls"]) == 4
    sources.update(day=13, outage="SEC")
    _refresh(failed)
    after = _open(tmp_path)
    assert _status(after)["price_attempt_at"] == "2026-11-12T22:00:00Z"
    assert _status(after)["price_status"] == "not_attempted"
    assert _status(after)["close"] is None
    assert "Last verified" in after.table[0].value.iloc[0]["Annual filed"]
    assert "private error" not in gzip.decompress(next(tmp_path.rglob("*.monitor.json.gz")).read_bytes()).decode()


def test_reload_never_leaks_to_another_profile_or_readded_identity(tmp_path, sources):
    _track(tmp_path, profile="default")
    app = _open(tmp_path)
    _refresh(app)
    assert not _open(tmp_path, profile="default").table
    tracking.remove_research_issuer("local", FICT.sec_cik, project_root=tmp_path)
    _track(tmp_path)
    assert not _open(tmp_path).table
    assert not app.run().table
    assert not monitor.latest_refresh_status(app.session_state, "local")


def test_failed_atomic_publication_preserves_prior_refresh(tmp_path, sources, monkeypatch):
    app = _open(tmp_path)
    _refresh(app)
    sources["day"] = 11
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise OSError("private filesystem error")

        patch.setattr(os, "replace", fail)
        _refresh(app)
        assert any("could not be saved" in warning.value.lower() for warning in app.warning)
    assert not list(tmp_path.rglob("*.tmp"))
    assert _status(_open(tmp_path))["close_date"] == "2026-11-10"


@pytest.mark.parametrize("retry", [False, True])
def test_failed_save_cannot_seed_later_checks_or_hide_a_pending_retry(tmp_path, sources, monkeypatch, retry):
    app = _open(tmp_path)
    if retry:
        sources.update(outage="Yahoo")
        _refresh(app)
    sources.update(day=11, outage=None, calls=[])
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise OSError("private filesystem error")

        patch.setattr(personal_refresh_store, "_publish_private_file", fail)
        _refresh(app, "retry" if retry else "check")
    assert any("could not be saved" in warning.value.lower() for warning in app.warning)
    assert not monitor.latest_refresh_status(app.session_state, "local") and not app.table
    assert app.session_state["personal-sec-filings:local:unverified"] == ((FICT.ticker, FICT.sec_cik),)
    sources["calls"].clear()
    app.run()
    assert not app.exception and not sources["calls"]
    assert "personal-sec-filings:local:unverified" not in app.session_state
    if retry:
        assert _status(app)["price_status"] == "unavailable"
        assert any(button.label == "Retry incomplete checks" for button in app.button)
    else:
        assert not app.table and not monitor.latest_refresh_status(app.session_state, "local")

    sources.update(day=12, outage="Yahoo")
    _refresh(app, "retry" if retry else "check")
    reopened = _open(tmp_path)
    assert sources["calls"] == [PROFILE, price_source_url(FICT.ticker)]
    assert _status(reopened)["close"] is None and _status(reopened)["price_success_at"] is None
    rows = reopened.session_state["personal-sec-filings:local"][1]
    assert [item["last_attempt_at"] for item in rows[0]["_history"]] == (
        ["2026-11-10T22:00:00Z", "2026-11-12T22:00:00Z"] if retry else ["2026-11-12T22:00:00Z"])
    assert "0 verified" in monitor.daily_check_summary(rows)[2]


@pytest.mark.parametrize("change", ["checksum", "unsafe_link", "wrong_issuer", "mode", "negative_price",
                                    "malformed_split", "retained_pre_split_bar", "pending_with_price"])
def test_reject_invalid_or_unsafe_history(tmp_path, sources, change):
    _refresh(_open(tmp_path))
    cache = next(tmp_path.rglob("*.monitor.json.gz"))
    data = json.loads(gzip.decompress(cache.read_bytes()))
    if change == "checksum":
        cache.write_bytes(b"truncated")
    elif change == "mode":
        cache.chmod(0o644)
    else:
        row = data["rows"][0]
        if change == "unsafe_link":
            row["quote"]["prices"]["source_url"] = "https://bad.invalid/"
        elif change == "wrong_issuer":
            row["sec_cik"] = OTHER.sec_cik
        elif change == "pending_with_price":
            row["pending_split"] = "2026-11-10"
        elif change == "malformed_split":
            row["quote"]["last_split"] = "2025-02-29"
        elif change == "retained_pre_split_bar":
            row["quote"]["last_split"] = "2026-11-09"
        else:
            row["quote"]["prices"]["bars"][-1]["close"] = -2
        data.pop("sha256")
        data["sha256"] = hashlib.sha256(tracking._json(data)).hexdigest()
        cache.write_bytes(gzip.compress(tracking._json(data)))
    reopened = _open(tmp_path)
    assert not reopened.table and not monitor.latest_refresh_status(reopened.session_state, "local")
    assert any("could not be verified" in warning.value for warning in reopened.warning)
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]


def test_partial_retry_checks_only_affected_issuer_and_revalidates_exchange(tmp_path, sources):
    _track(tmp_path, OTHER)
    _refresh(_open(tmp_path))
    original = _status(_open(tmp_path))
    sources.update(day=11, outage="other")
    _refresh(_open(tmp_path))
    sources.update(day=12, outage=None, calls=[])
    app = _open(tmp_path)
    _refresh(app, "retry")
    assert sources["calls"] == [
        f"https://data.sec.gov/submissions/CIK{OTHER.sec_cik}.json", price_source_url(OTHER.ticker)]
    assert original["close_date"] == "2026-11-10" and _status(app)["close_date"] == "2026-11-11"
    assert monitor.latest_refresh_status(app.session_state, "local")[(OTHER.ticker, OTHER.sec_cik)][
        "price_success_at"] == "2026-11-12T22:00:00Z"


def test_changed_venue_blocks_prior_close_even_after_reopen_and_repeated_failure(tmp_path, sources):
    _refresh(_open(tmp_path))
    sources.update(day=11, outage="Yahoo", venue="NYSE")
    _refresh(_open(tmp_path))
    after_change = _status(_open(tmp_path))
    assert after_change["close"] is None and not after_change["closes"]
    assert after_change["price_success_at"] == "2026-11-10T22:00:00Z"
    sources.update(day=12, venue="Nasdaq")
    _refresh(_open(tmp_path))
    assert _status(_open(tmp_path))["close"] is None


def test_slow_writer_cannot_replace_a_concurrent_check_or_readded_list(tmp_path, sources):
    from src.personal_refresh_store import load_refresh, save_refresh

    tracked = tracking.load_research_list("local", project_root=tmp_path)
    _refresh(_open(tmp_path))
    revision, old = load_refresh("local", tracked, project_root=tmp_path)
    sources.update(day=11)
    _refresh(_open(tmp_path))
    with pytest.raises(ValueError, match="changed"):
        save_refresh("local", tracked, old, project_root=tmp_path, revision=revision)
    assert _status(_open(tmp_path))["close_date"] == "2026-11-11"
    revision, old = load_refresh("local", tracked, project_root=tmp_path)
    tracking.remove_research_issuer("local", FICT.sec_cik, project_root=tmp_path)
    _track(tmp_path)
    with pytest.raises(ValueError, match="changed"):
        save_refresh("local", tracked, old, project_root=tmp_path, revision=revision)
    assert not _open(tmp_path).table


def test_split_barrier_and_short_history_keep_latest_dated_price_only(tmp_path, sources):
    sources["split_day"] = 9
    app = _open(tmp_path)
    _refresh(app)
    assert _status(app)["last_split"] == "2026-11-09"
    saved = _status(_open(tmp_path))
    assert saved["last_split"] == "2026-11-09"
    assert [day for day, _ in saved["closes"]] == ["2026-11-09", "2026-11-10"]
    sources.update(day=11, split_day=11)
    _refresh(_open(tmp_path))
    assert _status(_open(tmp_path))["closes"] == (("2026-11-11", 11),)


@pytest.mark.parametrize("reported", [None, 6])
def test_known_split_survives_missing_or_older_event_after_outage(tmp_path, sources, reported):
    sources.update(split_day=9)
    app = _open(tmp_path)
    _refresh(app)
    sources.update(day=11, outage="SEC")
    _refresh(app)
    failed = _status(_open(tmp_path))
    assert failed["close"] is None and failed["split_review_date"] == "2026-11-09"
    sources.update(day=12, outage=None, split_day=reported)
    _refresh(app, "retry")
    sources["calls"].clear()
    for status in (_status(app), _status(_open(tmp_path))):
        assert status["price_status"] == "checked" and status["close_date"] == "2026-11-12"
        assert status["last_split"] == "2026-11-09"
        assert [day for day, _ in status["closes"]] == ["2026-11-09", "2026-11-12"]
    assert not sources["calls"]


@pytest.mark.parametrize("split_day, recovery_day", [(None, 11), (9, 10)])
def test_delayed_close_keeps_last_verified_date_and_retries_without_rewriting_attempts(
        tmp_path, sources, split_day, recovery_day):
    from src.holdings_analytics import analyze_holdings
    from src.holdings_profile import Position

    sources.update(split_day=split_day)
    app = _open(tmp_path)
    _refresh(app)
    original = _status(app)
    # The next chart has only Nov 9 and earlier completed sessions.
    sources.update(day=11, completed_today=False, split_day=None)
    _refresh(app)
    sources["calls"].clear()
    reopened = _open(tmp_path)
    for view in (app, reopened):
        status = _status(view)
        assert status["filing_status"] == "checked" and status["price_status"] == "unavailable"
        assert status["price_attempt_at"] == status["filing_success_at"] == "2026-11-11T22:00:00Z"
        assert status["price_success_at"] == original["price_success_at"]
        assert status["close_date"] == "2026-11-10" and status["closes"] == original["closes"]
        assert "2026-11-09" in status["price_message"] and "2026-11-10" in status["price_message"]
        assert "Last verified" in view.table[0].value.iloc[0]["Yahoo close"]
        assert any(b.label == "Retry incomplete checks" for b in view.button)
    assert not sources["calls"]
    position = Position(FICT.ticker, FICT.sec_cik, 2)
    report = analyze_holdings((position,), {position.identity: _status(reopened)},
                              today=sources["now"].date(), positions_as_of="2026-11-10")
    assert report["totals"]["value"] is None
    sources.update(completed_today=True, close_day=recovery_day)
    _refresh(reopened, "retry")
    recovered = _open(tmp_path)
    assert _status(recovered)["close_date"] == f"2026-11-{recovery_day}"
    assert _status(recovered)["price_status"] == "checked"
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]
    rows = recovered.session_state["personal-sec-filings:local"][1]
    assert [entry["price_status"] for entry in rows[0]["_history"]] == ["checked", "unavailable", "checked"]
    assert "1 verified of 2 attempted" in monitor.daily_check_summary(rows)[2]


@pytest.mark.parametrize("change", ["exchange", "split"])
def test_delayed_close_never_revives_an_incompatible_prior_price(tmp_path, sources, change):
    _refresh(_open(tmp_path))
    sources.update(day=11, completed_today=False)
    if change == "exchange":
        sources.update(venue="NYSE", price_venue=("NYQ", "NYSE"))
    else:
        sources.update(split_day=9)
    _refresh(_open(tmp_path))
    sources.update(day=12, split_day=None)
    _refresh(_open(tmp_path), "retry")
    held = _status(_open(tmp_path))
    assert held["price_status"] == "unavailable" and held["filing_status"] == "checked"
    assert held["price_success_at"] == "2026-11-10T22:00:00Z"
    assert held["close"] is None and not held["closes"]
    if change == "split":
        assert held["split_review_date"] == "2026-11-09"
    sources.update(completed_today=True)
    _refresh(_open(tmp_path), "retry")
    recovered = _status(_open(tmp_path))
    assert recovered["price_status"] == "checked" and recovered["close_date"] == "2026-11-12"
    if change == "split":
        assert recovered["last_split"] == "2026-11-09" and recovered["closes"][0][0] == "2026-11-09"


def test_regressed_close_cannot_replace_a_known_post_split_quote(tmp_path, sources):
    sources.update(split_day=10)
    app = _open(tmp_path)
    _refresh(app)
    sources.update(day=11, split_day=None, completed_today=False)
    _refresh(app)
    for status in (_status(app), _status(_open(tmp_path))):
        assert status["price_status"] == "unavailable" and status["filing_status"] == "checked"
        assert "predates the split" in status["price_message"]
        assert status["price_success_at"] == "2026-11-10T22:00:00Z"
        assert not status["closes"] and status["close"] is None
    sources.update(day=12, completed_today=True)
    _refresh(app, "retry")
    assert _status(app)["closes"] == (("2026-11-12", 11),)
    assert _status(app)["last_split"] == "2026-11-10"


def test_split_before_first_close_survives_restart_and_missing_event(tmp_path, sources):
    app = _open(tmp_path)
    _refresh(app)
    sources.update(day=11, split_day=11, completed_today=False)
    _refresh(app)
    sources.update(split_day=None, outage="Yahoo")
    _refresh(_open(tmp_path), "retry")
    app = _open(tmp_path)
    assert _status(app)["split_review_date"] == "2026-11-11" and _status(app)["close"] is None
    sources.update(day=12, completed_today=True, outage=None)
    _refresh(app, "retry")
    restored = _status(_open(tmp_path))
    assert restored["last_split"] == "2026-11-11" and restored["closes"] == (("2026-11-12", 11),)
    assert "split_review_date" not in restored


def test_old_monitor_cache_retains_prices_with_unknown_split_coverage(tmp_path, sources):
    _track(tmp_path, OTHER)
    _refresh(_open(tmp_path))
    cache = next(tmp_path.rglob("*.monitor.json.gz"))
    data = json.loads(gzip.decompress(cache.read_bytes()))
    data["rows"][0]["quote"].pop("last_split")
    data.pop("sha256")
    data["sha256"] = hashlib.sha256(tracking._json(data)).hexdigest()
    cache.write_bytes(gzip.compress(tracking._json(data)))
    before = cache.read_bytes()
    sources["calls"].clear()
    app = _open(tmp_path)
    status = _status(app)
    assert "last_split" not in status and status["close"] == 11 and status["price_status"] == "checked"
    assert not sources["calls"] and cache.read_bytes() == before
    assert any(c.value == "Companies to retry · FICT" for c in app.caption)
    sources.update(day=11)
    _refresh(app, "retry")
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]
    reopened = _open(tmp_path)
    assert _status(reopened)["last_split"] is None
    assert not any(b.label == "Retry incomplete checks" for b in reopened.button)
    other = monitor.latest_refresh_status(reopened.session_state, "local")[OTHER.ticker, OTHER.sec_cik]
    assert other["price_success_at"] == "2026-11-10T22:00:00Z"


def test_split_without_post_split_quote_withholds_previous_value_until_close(tmp_path, sources):
    app = _open(tmp_path)
    _refresh(app)
    sources.update(day=11, split_day=11, completed_today=False)
    _refresh(app)
    for status in (_status(app), _status(_open(tmp_path))):
        assert status["filing_status"] == "checked" and status["price_status"] == "unavailable"
        assert "split basis" in status["price_message"]
        assert status["close"] is None and not status["closes"] and "last_split" not in status
    sources.update(completed_today=True)
    _refresh(app, "retry")
    assert _status(app)["last_split"] == "2026-11-11"
    assert _status(app)["closes"] == (("2026-11-11", 11),)


def test_monitor_attempt_history_is_bounded_and_keeps_last_good_timestamp(tmp_path, sources):
    from src.personal_refresh_store import load_refresh, record_attempt, save_refresh

    _refresh(_open(tmp_path))
    tracked = tracking.load_research_list("local", project_root=tmp_path)
    revision, rows = load_refresh("local", tracked, project_root=tmp_path)
    original = rows[0]
    for _ in range(45):
        attempt = dict(ticker=FICT.ticker, sec_cik=FICT.sec_cik, attempted_at="2026-11-11T00:00:00Z",
                       status="unavailable", message="Interrupted", price={"message": "Deferred"})
        record_attempt(attempt, rows[0])
        rows = [attempt]
    save_refresh("local", tracked, rows, project_root=tmp_path, revision=revision)
    _, latest = load_refresh("local", tracked, project_root=tmp_path)
    assert len(latest[0]["_history"]) == 40
    assert _status(_open(tmp_path))["filing_success_at"] == original["observed_at"]
    assert _status(_open(tmp_path))["close"] is None


def test_recovery_preserves_monitor_checks_without_contacting_providers(tmp_path, sources):
    import shutil

    _refresh(_open(tmp_path))
    restored = tmp_path / "restored"
    shutil.copytree(tmp_path / "outputs", restored / "outputs")
    sources.update(calls=[])
    assert _status(_open(restored))["close_date"] == "2026-11-10"
    assert not sources["calls"]


def test_missing_sec_contact_does_not_overwrite_or_pause_verified_history(tmp_path, sources, monkeypatch):
    _refresh(_open(tmp_path))
    cache = next(tmp_path.rglob("*.monitor.json.gz"))
    before = cache.read_bytes()
    sources.update(calls=[])
    monkeypatch.delenv("SEC_USER_AGENT")
    app = _open(tmp_path)
    _refresh(app)
    assert not sources["calls"] and cache.read_bytes() == before
    assert any("Previous checks are unchanged" in node.value for node in app.warning)
    assert _status(app)["close"] == 11


def test_workspace_mode_rejects_replay_even_with_cached_session(tmp_path, sources, monkeypatch):
    app = _open(tmp_path)
    _refresh(app)
    monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "workspace")
    assert not monitor.latest_refresh_status(app.session_state, "local")
    with pytest.raises(ValueError):
        personal_refresh_store.load_refresh("local", (FICT,), project_root=tmp_path)
    app.run()
    assert not app.exception and not app.table
    assert "personal-sec-filings:local" not in app.session_state


def test_cached_previous_price_requires_matching_listing(tmp_path, sources):
    _refresh(_open(tmp_path))
    sources.update(day=11, outage="Yahoo")
    _refresh(_open(tmp_path))
    cache = next(tmp_path.rglob("*.monitor.json.gz"))
    packet = json.loads(gzip.decompress(cache.read_bytes()))
    packet["rows"][0]["fallback_listing"]["exchanges"] = ["NYSE"]
    packet.pop("sha256")
    packet["sha256"] = hashlib.sha256(tracking._json(packet)).hexdigest()
    cache.write_bytes(gzip.compress(tracking._json(packet)))
    assert not _open(tmp_path).table


def test_source_history_shows_attempted_and_deferred_outcomes_without_network(tmp_path, sources):
    _track(tmp_path, OTHER)
    _refresh(_open(tmp_path))
    sources.update(day=11, outage="Yahoo")
    _refresh(_open(tmp_path))
    sources["calls"].clear()
    app = _open(tmp_path)
    assert not any("95% target" in item.value for item in app.caption)
    app.session_state["monitor-history:local"] = True
    app.run()
    assert not app.exception and not sources["calls"]
    assert len(app.dataframe) == 1
    rows = app.dataframe[0].value
    assert rows.shape[0] == 4
    assert any("Daily checks · 2/10 days" in item.value for item in app.caption)
    assert rows["Yahoo close"].tolist() == ["Unavailable", "Not attempted", "Checked", "Checked"]
    assert any("2 verified of 3 attempted" in item.value and "1 deferred" in item.value for item in app.caption)
    assert any("Yahoo close · 66.67%" in item.value and "1 unavailable" in item.value for item in app.caption)
    assert any("SEC filings · 100.00%" in item.value and "4 verified of 4 attempted" in item.value
               for item in app.caption)
    assert any("95% target" in item.value and "40 checks per company" in item.value for item in app.caption)
    assert any("Last attempted 2026-11-11" in item.value and "Last verified 2026-11-10" in item.value
               for item in app.caption)


def test_retry_is_immediately_available_after_failed_check_and_clears_on_recovery(tmp_path, sources):
    app = _open(tmp_path)
    sources.update(outage="Yahoo")
    _refresh(app)
    assert app.button(key="personal-sec-filings:local:retry")
    sources.update(day=11, outage=None)
    _refresh(app, "retry")
    assert _status(app)["close_date"] == "2026-11-11"
    assert not any(button.key.endswith(":retry") for button in app.button)
    app.run()
    assert sources["calls"] == [PROFILE, price_source_url("FICT")] * 2


def test_all_deferred_source_has_no_rate_and_failed_source_has_zero(tmp_path, sources):
    sources.update(outage="SEC")
    _refresh(_open(tmp_path))
    app = _open(tmp_path)
    app.session_state["monitor-history:local"] = True
    app.run()
    assert not app.exception and sources["calls"] == [PROFILE]
    assert any("SEC filings · 0.00%" in item.value and "0 verified of 1 attempted" in item.value
               for item in app.caption)
    assert any("Yahoo close · No attempts" in item.value and "%" not in item.value
               and "1 deferred" in item.value for item in app.caption)


def test_older_observation_remains_an_attempt_but_never_a_success():
    text = monitor._source_check_caption("Yahoo close", ["checked"] * 38 + ["stale", "unavailable", "not_attempted"])
    assert "95.00%" in text and "38 verified of 40 attempted" in text
    assert "1 older" in text and "1 unavailable" in text and "1 deferred" in text


def _attempt(day, filing="checked", price="checked", hour=22):
    return dict(last_attempt_at=f"2026-11-{day:02d}T{hour:02d}:00:00Z", filing_status=filing, price_status=price)


def test_daily_checks_use_first_result_per_eastern_day_and_never_mix_sources():
    # The second UTC date still belongs to the first evening in Toronto.
    first = [_attempt(10, "unavailable", "not_attempted"), _attempt(11, hour=1), _attempt(11)]
    second = [_attempt(10, price="stale")]
    header, filings, prices = monitor.daily_check_summary([dict(_history=first), dict(_history=second)])
    assert "2/10 days" in header and "2026-11-10" in header and "2026-11-11" in header
    assert "2 verified of 3 attempted" in filings and "1 unavailable" in filings
    assert "1 verified of 2 attempted" in prices and "1 older" in prices and "1 deferred" in prices
    assert all("1 missing" in line and "Collecting" in line for line in (filings, prices))


def test_daily_retries_use_final_outcome_for_each_company_and_source_independently():
    rows = [
        dict(ticker="A", _history=[_attempt(10, price="stale"), _attempt(10),
                                   _attempt(10, price="unavailable"), _attempt(11)]),
        dict(ticker="B", _history=[_attempt(10, "unavailable", "not_attempted"), _attempt(10, price="stale")]),
    ]
    (_, filings, prices), retries = monitor._daily_check_report(rows)
    assert "1 recovered on retry" in filings and "0 incomplete after retry" in filings
    assert "0 recovered on retry" in prices and "2 incomplete after retry" in prices
    assert "1 verified of 2 attempted" in prices and "1 deferred" in prices
    assert retries == [
        {"Date (ET)": "2026-11-10", "Company": "A", "Retries": 2,
         "SEC filings": "Verified → Verified", "Yahoo close": "Older → Unavailable"},
        {"Date (ET)": "2026-11-10", "Company": "B", "Retries": 1,
         "SEC filings": "Unavailable → Verified", "Yahoo close": "Deferred → Older"},
    ]


def test_daily_retry_table_excludes_uncertain_and_out_of_window_days():
    entries = [_attempt(1)] * 29 + [_attempt(2)] * 2 + [_attempt(day) for day in range(3, 12)]
    _, retries = monitor._daily_check_report([dict(ticker="A", _history=entries)])
    assert [row["Date (ET)"] for row in retries] == ["2026-11-02"]
    entries[-1] = _attempt(10)
    _, retries = monitor._daily_check_report([dict(ticker="A", _history=entries)])
    assert [row["Date (ET)"] for row in retries] == ["2026-11-10", "2026-11-02"]
    _, retries = monitor._daily_check_report([dict(ticker="A", _history=entries[:-1])])
    assert [row["Date (ET)"] for row in retries] == ["2026-11-02", "2026-11-01"]


def test_daily_checks_limit_window_and_require_all_eligible_slots_before_assessing():
    history = [[_attempt(day) for day in range(1, 12)] for _ in range(4)]
    history[0][:4] = [_attempt(day, "unavailable", "not_attempted") for day in range(1, 5)]
    rows = [dict(_history=entries) for entries in history]
    header, filings, prices = monitor.daily_check_summary(rows)
    assert "10/10 days" in header and "2026-11-02" in header and "38 of 40" in header
    assert "37 verified of 40 attempted" in filings and "Below target" in filings
    assert "37 verified of 37 attempted" in prices and "3 deferred" in prices and "Collecting" in prices
    history[0][1] = _attempt(2)
    assert "Target met" in monitor.daily_check_summary(rows)[1]


def test_daily_checks_hold_the_first_day_when_retention_may_have_removed_earlier_attempts():
    entries = [_attempt(1)] * 31 + [_attempt(day) for day in range(2, 11)]
    _, filings, prices = monitor.daily_check_summary([dict(_history=entries)])
    assert all("9 verified of 9 attempted" in line and "1 missing" in line and "Collecting" in line
               for line in (filings, prices))
    assert monitor.daily_check_summary([]) == ()


def test_interrupted_restriction_save_restores_matching_list_and_cache(tmp_path, sources, monkeypatch):
    sources["split_day"] = 9
    _refresh(_open(tmp_path))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    original = os.replace

    def fail_cache_rename(src, dst, **kwargs):
        if str(dst).endswith(".monitor.json.gz"):
            raise OSError("interrupted")
        return original(src, dst, **kwargs)

    monkeypatch.setattr(os, "replace", fail_cache_rename)
    with pytest.raises(OSError, match="interrupted"):
        _track(tmp_path, OTHER)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    assert _status(_open(tmp_path))["last_split"] == "2026-11-09"


@pytest.mark.parametrize("fault", ["issuer", "split", "inventory", "extra"])
def test_restrictions_require_exact_verified_identity_and_dates(tmp_path, sources, fault):
    _refresh(_open(tmp_path))
    tracked = _track(tmp_path, OTHER)
    cache, = tmp_path.rglob("*.monitor.json.gz")
    packet = json.loads(gzip.decompress(cache.read_bytes()))
    record = packet["rows"][0]
    if fault == "issuer":
        record["sec_cik"] = OTHER.sec_cik
    elif fault == "split":
        record["split"] = "2099-12-31"
    elif fault == "inventory":
        record["inventory"]["packet_digest"] = "9" * 64
    else:
        record["quote"] = {}
    packet.pop("sha256")
    packet["sha256"] = hashlib.sha256(tracking._json(packet)).hexdigest()
    cache.write_bytes(gzip.compress(tracking._json(packet)))
    with pytest.raises(ValueError):
        personal_refresh_store.load_refresh("local", tracked, project_root=tmp_path)


@pytest.mark.parametrize("edit", ["added", "readded"])
def test_refresh_requires_the_displayed_list_before_any_network_request(tmp_path, sources, edit):
    app = _open(tmp_path)
    if edit == "added":
        tracked = _track(tmp_path, OTHER)
    else:
        tracking.remove_research_issuer("local", FICT.sec_cik, project_root=tmp_path)
        tracked = _track(tmp_path)
    app.session_state["test_tracked"] = tracked
    _refresh(app)
    assert not sources["calls"] and not list(tmp_path.rglob("*.gz"))
    assert any("No requests were sent" in warning.value for warning in app.warning)
    assert any("Companies to check" in label.value and tracked[-1].ticker in label.value for label in app.caption)
    _refresh(app)
    assert len(sources["calls"]) == 2 * len(tracked)


def test_stale_retry_cannot_expand_to_newly_incomplete_companies(tmp_path, sources):
    _track(tmp_path, OTHER)
    app = _open(tmp_path)
    sources.update(outage="other")
    _refresh(app)
    assert any(c.value == "Companies to retry · OTHER" for c in app.caption)
    sources.update(day=11, outage="SEC")
    _refresh(_open(tmp_path))
    sources.update(day=12, outage=None, calls=[])
    cache, = tmp_path.rglob("*.monitor.json.gz")
    before = cache.read_bytes()
    _refresh(app, "retry")
    assert not sources["calls"] and before == cache.read_bytes()
    assert any("No requests were sent" in warning.value for warning in app.warning)
    assert any(c.value == "Companies to retry · FICT, OTHER" for c in app.caption)
    _refresh(app, "retry")
    assert len(sources["calls"]) == 4 and _status(app)["price_status"] == "checked"
