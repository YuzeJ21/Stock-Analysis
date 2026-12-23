"""An unavailable refresh cannot restore a multiple or DCF superseded by a prior filing."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from src.holding_disclosures import disclosure_summary
from src.holdings_review_ui import _apply_prior_filing_checks, _inventories
from src.holdings_valuation import valuation_row
from src.online_research_context_store import _snapshot
from test_holding_disclosures import _packet
from test_holdings_fundamentals import FICT, KEY, _amended, _context, _periods
from test_holdings_valuation import _source
from test_personal_refresh_store import OTHER, _open, _refresh, _track, monitor_sources as monitor_sources


NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def _resolve(state, inventories):
    key = "personal-sec-filings:local"
    state = {key: state[key]}
    fresh = _inventories(state, (FICT,), inventories)
    return _apply_prior_filing_checks(state, (FICT,), fresh, now=NOW)


def _failed(inventory):
    row = dict(status="unavailable", ticker=FICT.ticker, sec_cik=FICT.sec_cik,
               _history=[dict(filing_success_at=inventory["observed_at"])], _last_inventory=inventory)
    return {"personal-sec-filings:local": ((KEY,), [row], None)}


def test_amendment_continues_to_block_only_affected_reporting_basis_after_interruption():
    before = _snapshot(_context())
    amended = _context(_amended)["filing_inventory"]
    selected, prior = _resolve(_failed(amended), {KEY: before["context"]["filing_inventory"]})
    assert prior == {KEY} and selected[KEY]["latest"]["annual"]["form"] == "10-K/A"
    assert _periods(before, inventory=selected[KEY]).keys() == {"quarterly"}
    row = valuation_row(FICT, _snapshot(_source()), profile_key="local", today=NOW.date(), inventory=selected[KEY])
    assert not row["annual"] and "filing changed" in row["annual_reason"]
    assert not row["peer"] and "filing changed" in row["peer_reason"]


def test_saving_an_older_observation_after_an_amendment_keeps_dcf_held_during_an_outage(tmp_path):
    from src.holdings_review_ui import _saved_research
    from src.online_research_context_store import save_research_context
    from test_online_filing_context import _filing, _inventory
    from test_online_research_context_store import context

    scope = dict(profile_key="local", project_root=tmp_path)
    amendment = _inventory([_filing(), _filing("2025-12-31", "2026-11-03", "0000001234-26-000038", "10-K/A")])
    save_research_context(context(profile_key="local", observed_at=amendment["observed_at"],
                                  filing_inventory=amendment), ticker=FICT.ticker, sec_cik=FICT.sec_cik, **scope)
    latest = save_research_context(_source(), ticker=FICT.ticker, sec_cik=FICT.sec_cik, **scope)
    saved, inventories, unavailable = _saved_research(None, [FICT], scope)
    assert not unavailable and saved[KEY] == latest
    older = latest["context"]["filing_inventory"]
    selected, prior = _resolve(_failed(older), inventories)
    assert selected[KEY] == amendment and not prior
    row = valuation_row(FICT, saved[KEY], profile_key="local", today=NOW.date(), inventory=selected[KEY])
    assert not row["annual"] and "filing changed" in row["annual_reason"]
    assert not row["peer"] and "filing changed" in row["peer_reason"]


@pytest.mark.parametrize("issue", ["wrong_issuer", "timestamp", "digest", "newer_saved"])
def test_mismatches_and_older_checks_cannot_displace_the_selected_filing(issue):
    inventory = _context(_amended)["filing_inventory"]
    state = _failed(deepcopy(inventory))
    row = state["personal-sec-filings:local"][1][0]
    current = _context()["filing_inventory"]
    if issue == "wrong_issuer":
        row["sec_cik"] = "0000009999"
    elif issue == "timestamp":
        row["_history"][-1]["filing_success_at"] = None
    elif issue == "digest":
        row["_last_inventory"]["packet_digest"] = "0" * 64
    else:
        current["observed_at"] = "2026-12-01T09:00:00Z"
    assert _apply_prior_filing_checks(state, (FICT,), {KEY: current}, now=NOW) == ({KEY: current}, set())


def test_reopen_after_failed_request_keeps_the_original_hold_until_recovery(tmp_path, sources):
    app = _open(tmp_path)
    _refresh(app)
    saved, prior = _resolve(app.session_state, {})
    assert not prior and KEY in saved
    sources.update(day=11, outage="SEC")
    _refresh(app)
    calls = list(sources["calls"])
    for reader in (app, _open(tmp_path)):
        selected, prior = _resolve(reader.session_state, {})
        assert prior == {KEY} and selected == saved
        summary = disclosure_summary(FICT, _packet(), today=NOW.date(), inventory=selected[KEY])
        assert summary["pe"] is summary["adjusted_pe"] is None and "withheld" in summary["status"]
    assert sources["calls"] == calls
    sources.update(day=12, outage=None)
    _refresh(app)
    latest, prior = _resolve(app.session_state, {})
    assert not prior and latest[KEY]["observed_at"] > saved[KEY]["observed_at"]


def test_corrupt_monitor_history_never_clears_disclosure_or_dcf_holds(tmp_path, monkeypatch):
    import json
    import socket
    from src.personal_refresh_store import load_refresh, record_attempt, save_refresh
    from test_holdings_profile import _position, _save
    from test_holdings_review_ui import _html, _open as open_monitor, _section
    from test_online_filing_context import _filing
    from test_online_research_context_store import save
    from test_personal_filing_check import CLOSE_CHECK_TIME, SCOPE, check, response

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("Unexpected network request"))
    tracked = _track(tmp_path)
    _save(tmp_path, tracked, [_position(tracked[0], 2, 100)], as_of="2025-01-01")
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({FICT.sec_cik: _packet()}))
    path.chmod(0o600)
    amendment = _filing("2025-12-31", "2026-11-09", "0000001234-26-000003", "10-K/A")
    row, = check(tmp_path, response([amendment]), tracked[0], observed_at=CLOSE_CHECK_TIME)
    revision, _ = load_refresh("local", tracked, project_root=tmp_path)
    record_attempt(row, {})
    save_refresh("local", tracked, [row], project_root=tmp_path, revision=revision)
    cache, = tmp_path.rglob("*.monitor.json.gz")
    original = cache.read_bytes()
    app = open_monitor(tmp_path)
    _section(app, "Financials")
    assert "multiples withheld" in _html(app)
    cache.write_bytes(b"interrupted")
    app.run()
    assert not app.exception and "multiples withheld" in _html(app) and "15.0×" not in _html(app)
    save(_source(), tmp_path, **SCOPE)
    app = open_monitor(tmp_path)
    _section(app, "Valuation")
    assert not any("Annual revenue ·" in node.value for node in app.markdown)
    _section(app, "Thesis")
    assert app.button(key="hp-evidence-" + FICT.sec_cik)
    assert cache.read_bytes() == b"interrupted"
    cache.write_bytes(original)
    _section(app, "Valuation")
    assert not any("could not be verified" in node.value for node in app.warning)
    assert "filing changed" in app.dataframe[0].value.iloc[0]["DCF revenue basis"]


def test_watchlist_addition_retains_restrictions_but_never_prices_or_prior_attempts(tmp_path, sources):
    from src import personal_filing_check as monitor
    from src.personal_refresh_store import load_refresh

    sources["split_day"] = 9
    app = _open(tmp_path)
    _refresh(app)
    saved, _ = _resolve(app.session_state, {})
    tracked = _track(tmp_path, OTHER)
    sources.update(calls=[], split_day=None)
    app = _open(tmp_path)
    assert not app.table and not monitor.latest_refresh_status(app.session_state, "local")
    assert not any(button.label == "Retry incomplete checks" for button in app.button)
    assert any("watchlist changed" in c.value for c in app.caption)
    assert not sources["calls"]
    retained, prior = _resolve(app.session_state, {})
    assert prior == {KEY} and retained == saved
    summary = disclosure_summary(FICT, _packet(), today=NOW.date(), inventory=retained[KEY])
    assert summary["pe"] is summary["adjusted_pe"] is None
    _, rows = load_refresh("local", tracked, project_root=tmp_path)
    assert all(not r["_history"] and not r.get("_last_quote") for r in rows)
    assert rows[0]["_pending_split"] == "2026-11-09" and not rows[1]["_pending_split"]
    assert rows[1]["_last_inventory"] is None
    sources.update(day=11, outage="SEC")
    _refresh(app)
    assert _resolve(_open(tmp_path).session_state, {}) == (saved, {KEY})
    sources.update(day=12, outage=None)
    _refresh(app, "retry")
    after = _open(tmp_path)
    checked = monitor.latest_refresh_status(after.session_state, "local")
    assert checked[KEY]["last_split"] == "2026-11-09"
    assert checked[OTHER.ticker, OTHER.sec_cik]["last_split"] is None
    assert not _resolve(after.session_state, {})[1]
    _, rows = load_refresh("local", tracked, project_root=tmp_path)
    assert [len(row["_history"]) for row in rows] == [2, 2]


def test_several_membership_edits_drop_removed_issuer_even_if_readded(tmp_path, sources):
    from src.personal_refresh_store import load_refresh
    from src.personal_research_list import remove_research_issuer

    _track(tmp_path, OTHER)
    sources.update(split_day=9)
    _refresh(_open(tmp_path))
    remove_research_issuer("local", FICT.sec_cik, project_root=tmp_path)
    tracked = _track(tmp_path, FICT)
    _, rows = load_refresh("local", tracked, project_root=tmp_path)
    assert rows[0]["ticker"] == OTHER.ticker and rows[0]["_pending_split"] == "2026-11-09"
    assert rows[0]["_last_inventory"] and rows[1]["ticker"] == FICT.ticker
    assert not rows[1]["_pending_split"] and not rows[1]["_last_inventory"]
    assert _resolve(_open(tmp_path).session_state, {}) == ({}, set())


def test_split_reaches_setup_after_watchlist_edit_before_any_new_requests(tmp_path, sources):
    from datetime import date

    from test_holdings_profile import _load, _position, _save
    from test_holdings_review_ui import _html, _open as open_monitor, _section
    from src.personal_research_list import load_research_list

    tracked = load_research_list("local", project_root=tmp_path)
    _save(tmp_path, tracked, (_position(tracked[0], 2, 100),), as_of="2025-01-01")
    sources.update(split_day=9)
    _refresh(_open(tmp_path))
    tracked = _track(tmp_path, OTHER)
    previous = _load(tmp_path, tracked)
    sources.update(calls=[])
    app = open_monitor(tmp_path)
    assert "split was disclosed for 2026-11-09" in _html(app)
    _section(app, "Setup")
    app.date_input[0].set_value(date(2026, 11, 10))
    next(b for b in app.button if b.label == "Confirm and save positions").click().run()
    assert not app.exception and app.error and any("I checked FICT" in c.label for c in app.checkbox)
    assert previous == _load(tmp_path, tracked) and not sources["calls"]


@pytest.mark.parametrize("prior_check", [False, True])
def test_concurrent_split_disclosure_blocks_save_until_reviewed(tmp_path, sources, monkeypatch, prior_check):
    from datetime import date

    from src import holdings_profile_ui, personal_filing_check as monitor
    from src.personal_refresh_store import load_refresh, save_refresh
    from src.personal_research_list import load_research_list
    from test_holdings_profile import _load, _position, _save
    from test_holdings_review_ui import _open as open_monitor, _section
    from test_personal_filing_check import AGENT

    tracked = load_research_list("local", project_root=tmp_path)
    previous = _save(tmp_path, tracked, (_position(tracked[0], 2, 100),), as_of="2025-01-01")
    if prior_check:
        _refresh(_open(tmp_path))
    app = open_monitor(tmp_path)
    _section(app, "Setup")
    app.date_input[0].set_value(date(2026, 11, 11))
    original = holdings_profile_ui.save_positions

    def racing_save(*args, **kwargs):
        monkeypatch.setattr(holdings_profile_ui, "save_positions", original)
        sources.update(split_day=9, day=11)
        revision, rows = load_refresh("local", tracked, project_root=tmp_path)
        fresh = monitor.refresh_tracked(tracked, rows, profile_key="local", project_root=tmp_path, user_agent=AGENT)
        save_refresh("local", tracked, fresh, project_root=tmp_path, revision=revision)
        return original(*args, **kwargs)

    monkeypatch.setattr(holdings_profile_ui, "save_positions", racing_save)

    def submit():
        next(b for b in app.button if b.label == "Confirm and save positions").click().run()
        assert not app.exception

    submit()
    assert any("Monitor checks changed" in w.value for w in app.warning)
    assert _load(tmp_path, tracked) == previous
    sources["calls"].clear()
    submit()
    assert app.error and _load(tmp_path, tracked) == previous
    next(c for c in app.checkbox if "I checked FICT" in c.label).check()
    submit()
    updated = _load(tmp_path, tracked)
    assert updated.as_of == "2026-11-11" and updated.positions == previous.positions
    assert not sources["calls"]
