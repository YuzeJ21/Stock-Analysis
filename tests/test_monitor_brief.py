"""Return visits to a private list must work even without market access."""

from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src.company_research_notes import CompanyNotesScope, notes_paths
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_personal_research_list import _inbox_app, add_reviewed


def _app(tmp_path):
    app = AppTest.from_function(_inbox_app)
    app.session_state["test_root"] = str(tmp_path)
    app.run(timeout=15)
    assert not app.exception
    return app


def _schedule(tmp_path, due):
    issuer, = add_reviewed(tmp_path, "AMD")
    path = notes_paths(CompanyNotesScope("local", issuer.ticker, issuer.sec_cik), project_root=tmp_path).journal
    append_journal_entry(path, replace(entry("local", issuer.ticker), review_due_date=due))
    return issuer


def test_overdue_journal_opens_exact_issuer_without_filing(tmp_path):
    issuer = _schedule(tmp_path, "2026-01-02")
    app = _app(tmp_path)
    assert "Journal review overdue · 2026-01-02" in [c.value for c in app.caption]
    app.button(key="filing-review-journal:" + issuer.sec_cik).click().run()
    assert not app.exception
    assert app.query_params["notes_cik"] == [issuer.sec_cik]
    assert app.query_params["section"] == ["notes"]
    assert app.query_params["ticker"] == [issuer.ticker]


def _monitor_to_discover():
    import streamlit as st
    from pathlib import Path
    from src.personal_research_list_ui import render_filing_inbox
    from src.dashboard import render_online_company_search

    if st.query_params.get("page") == "discover":
        render_online_company_search(profile_key=st.session_state.get("active_profile", "local"))
    else:
        render_filing_inbox(st, "local", project_root=Path(st.session_state["test_root"]))


def test_missing_baseline_opens_selected_search_without_fetch_or_old_identity(tmp_path, monkeypatch):
    from src.online_company_search import ONLINE_COMPANY_SESSION_KEY
    from src import dashboard

    def forbidden(*args, **kwargs):
        raise AssertionError("Search requires explicit submission")

    monkeypatch.setattr(dashboard, "search_sec_company_candidates", forbidden)
    monkeypatch.setattr(dashboard, "BASE_DIR", tmp_path)
    add_reviewed(tmp_path, "AMD")
    issuers = add_reviewed(tmp_path, "DUK")
    app = AppTest.from_function(_monitor_to_discover, default_timeout=20)
    app.session_state["test_root"] = str(tmp_path)
    app.session_state[ONLINE_COMPANY_SESSION_KEY] = {"query": "Previous"}
    app.run()
    app.selectbox(key="baseline-company:local").select(issuers[1]).run()
    app.button(key="baseline-search:local").click().run()
    assert not app.exception
    assert app.query_params["page"] == ["discover"]
    assert app.text_input(key="online-company-query").value == "DUK"
    assert ONLINE_COMPANY_SESSION_KEY not in app.session_state


def test_stale_baseline_button_does_not_handoff_a_removed_company(tmp_path):
    from src.personal_research_list import remove_research_issuer

    issuer, = add_reviewed(tmp_path, "AMD")
    app = _app(tmp_path)
    remove_research_issuer("local", issuer.sec_cik, project_root=tmp_path)
    app.button(key="baseline-search:local").click().run()
    assert not app.exception and not app.query_params
    assert "online-company-query" not in app.session_state


def _tracked_lookup(tmp_path, monkeypatch, *candidates):
    from src import dashboard
    from src.online_company_search import ONLINE_COMPANY_SESSION_KEY
    from src.personal_research_list import add_research_issuer
    from test_personal_research_list import search_session

    issuer, = add_research_issuer("local", "FICT", "0000001234",
                                  search_session(("FICT", "0000001234", False)), project_root=tmp_path)
    monkeypatch.setattr(dashboard, "BASE_DIR", tmp_path)
    monkeypatch.setattr(dashboard, "search_sec_company_candidates", lambda query, **kw:
                        dict(search_session(*candidates)[ONLINE_COMPANY_SESSION_KEY], query=query))
    app = AppTest.from_function(_monitor_to_discover, default_timeout=20)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    app.button(key="baseline-search:local").click().run()
    assert not app.exception
    assert any("CIK 0000001234" in c.value for c in app.caption)
    app.text_input(key="online-company-query").set_value("  fict ")
    next(b for b in app.button if b.label == "Search company").click().run()
    assert not app.exception
    return app, issuer


@pytest.mark.parametrize("matches", [
    [],
    [("FICT", "0000009999", False)],
    [("FICT", "0000001234", True)],
    [("FICT", "0000001234", False), ("FICT", "0000001234", False)],
    [("FICT", "0000001234", False), ("FICT", "0000009999", False)],
    [("FICTB", "0000001234", False)],
])
def test_baseline_requires_one_exact_ticker_and_cik(tmp_path, monkeypatch, matches):
    app, _ = _tracked_lookup(tmp_path, monkeypatch, *matches)
    assert not any(b.label.startswith("Open ") for b in app.button)
    assert "page=company-workbench" not in "".join(m.value for m in app.markdown)
    assert any("CIK 0000001234" in w.value and "Monitor" in w.value for w in app.warning)


def test_baseline_keeps_exact_match_and_releases_on_another_explicit_search(tmp_path, monkeypatch):
    app, _ = _tracked_lookup(tmp_path, monkeypatch,
                             ("FICT", "0000001234", False), ("FICTB", "0000001234", False))
    actions = [b for b in app.button if b.label.startswith("Open ")]
    assert [b.label for b in actions] == ["Open FICT company evidence"]
    assert actions[0].key.startswith("tracked-sec-match-")
    assert "FICTB" in "".join(m.value for m in app.markdown)
    assert "page=company-workbench" not in "".join(m.value for m in app.markdown)
    app.text_input(key="online-company-query").set_value("FICTB")
    next(b for b in app.button if b.label == "Search company").click().run()
    assert not app.exception
    assert [b.label for b in app.button if b.label.startswith("Open ")] == [
        "Open FICT company evidence", "Open FICTB company evidence",
    ]


@pytest.mark.parametrize("change", ["none", "issuer", "stale_response", "removed", "profile", "cleared"])
def test_tracked_search_revalidates_on_open(tmp_path, monkeypatch, change):
    from src.online_company_search import ONLINE_COMPANY_SESSION_KEY
    from src.personal_research_list import remove_research_issuer
    from src.personal_research_list_ui import TRACKED_SEARCH_KEY
    from test_personal_research_list import search_session

    app, issuer = _tracked_lookup(tmp_path, monkeypatch, ("FICT", "0000001234", False))
    if change == "removed":
        remove_research_issuer("local", issuer.sec_cik, project_root=tmp_path)
    elif change == "cleared":
        del app.session_state[TRACKED_SEARCH_KEY]
    elif change in {"issuer", "stale_response"}:
        cik = "0000009999" if change == "issuer" else issuer.sec_cik
        app.session_state[ONLINE_COMPANY_SESSION_KEY] = dict(
            search_session(("FICT", cik, False))[ONLINE_COMPANY_SESSION_KEY],
            query="FICT" if change == "issuer" else "OTHER",
        )
    elif change == "profile":
        app.session_state["active_profile"] = "default"
        app.run()
        assert not any(b.label.startswith("Open ") for b in app.button)
        return
    next(b for b in app.button if b.label == "Open FICT company evidence").click().run()
    assert not app.exception
    if change == "none":
        assert app.query_params["page"] == ["company-workbench"]
        assert app.query_params["ticker"] == ["FICT"]
    else:
        assert app.query_params["page"] == ["discover"]
        assert "ticker" not in app.query_params


def test_only_completed_matched_closes_in_watchlist_and_ambiguous_data_is_held():
    from datetime import date, timedelta
    from src.monitor_brief import price_review
    from src.online_company_prices import price_source_url
    from src.personal_research_list import TrackedIssuer

    today = date(2026, 12, 15)
    issuer = TrackedIssuer("FICT", "0000000123", "Company", "saved_research")
    days = [d for i in range(36, -1, -1) if (d := today - timedelta(days=i)).weekday() < 5
            and d != date(2026, 11, 26)][-22:]
    bars = tuple((d.isoformat(), 100 + i) for i, d in enumerate(days))
    check = dict(closes=bars, close=121, close_date=str(today), currency="USD",
                 price_status="checked", price_url=price_source_url(issuer.ticker))
    quote = price_review(issuer, check, today)
    assert quote.amount == "$121.00" and quote.changes == ("+0.83%", "+4.31%", "+21.00%")
    for bad in (dict(price_url=price_source_url("OTHER")), dict(currency="CAD"),
                dict(close=float("nan")), dict(close=True), dict(close_date="2026-12-16")):
        assert price_review(issuer, {**check, **bad}, today).amount == "—"
    for bad in (dict(closes=bars[::-1]), dict(closes=bars[:-1]), dict(closes=bars+bars),
                dict(closes=[("2026-11-10", 1), bars[-1]]), dict(price_status="unavailable")):
        assert price_review(issuer, {**check, **bad}, today).changes == ("—",) * 3
    assert price_review(issuer, dict(check, closes=bars[-2:]), today).changes == ("+0.83%", "—", "—")
    assert "Historical" in price_review(issuer, check, today + timedelta(days=8)).date_label


@pytest.mark.parametrize("missing,expected", [
    (-2, ("—", "—", "—")), (-4, ("+0.83%", "—", "—")), (-13, ("+0.83%", "+4.31%", "—")),
])
def test_watchlist_never_skips_over_missing_sessions_or_counts_non_trading_rows(missing, expected):
    from datetime import date
    from src.monitor_brief import price_review
    from src.online_company_prices import price_source_url
    from test_holdings_review_ui import _DAYS
    from test_personal_filing_check import FICT

    bars = [(d, 100 + i) for i, d in enumerate(_DAYS)]
    bars.pop(missing)
    bars.insert(0, ("2026-11-12", 98))
    check = dict(closes=bars, close=121, close_date=_DAYS[-1], currency="USD", price_status="checked",
                 price_url=price_source_url(FICT.ticker))
    quote = price_review(FICT, check, date.fromisoformat(_DAYS[-1]))
    assert quote.amount == "$121.00" and quote.changes == expected
    assert len(quote.periods) == 3 - expected.count("—")


def test_watchlist_respects_the_latest_split_without_hiding_later_complete_windows():
    from datetime import date
    from src.monitor_brief import price_review
    from src.online_company_prices import price_source_url
    from test_holdings_review_ui import _DAYS
    from test_personal_filing_check import FICT

    status = dict(closes=[(d, 100 + i) for i, d in enumerate(_DAYS)], close=121, close_date=_DAYS[-1],
                  currency="USD", price_status="checked", price_url=price_source_url(FICT.ticker))
    today = date.fromisoformat(_DAYS[-1])
    assert price_review(FICT, dict(status, last_split=_DAYS[-6]), today).changes == ("+0.83%", "+4.31%", "—")
    for damage in (dict(last_split="bad"), dict(last_split=_DAYS[-1]), dict(split_review_date=_DAYS[-1])):
        assert price_review(FICT, dict(status, **damage), today).changes == ("—",) * 3


def test_watchlist_shows_completed_closes_across_a_holiday_and_flags_premature_checks():
    from datetime import date
    from src.monitor_brief_ui import watchlist_html
    from src.online_company_prices import price_source_url
    from src.personal_research_list import FilingFollowUps, FilingInboxRow
    from test_personal_filing_check import FICT

    row = (FICT, FilingInboxRow(FICT, "no_saved_filing"), FilingFollowUps())
    quote = dict(closes=[("2026-11-25", 10), ("2026-11-27", 11)], close=11, close_date="2026-11-27",
                 currency="USD", price_status="checked", filing_status="checked",
                 price_success_at="2026-11-27T17:59:59Z", price_url=price_source_url(FICT.ticker))

    def render():
        return watchlist_html([row], {}, {(FICT.ticker, FICT.sec_cik): quote}, today=date(2026, 11, 27))

    early = render()
    assert "$11.00" not in early and "+10.00%" not in early and "1 with source issues" in early
    quote["price_success_at"] = "2026-11-27T18:00:00Z"
    html = render()
    assert "$11.00" in html and "+10.00%" in html and "1 session from 2026-11-25" in html
    assert "1 checked" in html and "21 sessions" in html
    quote["filing_comparison_incomplete"] = True
    assert "1 with source issues" in render() and "+10.00%" in render()


def test_period_events_separate_recorded_work_from_supported_upcoming_events():
    from datetime import date
    from types import SimpleNamespace
    from src.personal_research_list import FilingFollowUps, FilingInboxRow, FilingSource, FilingUpdates, TrackedIssuer
    from src.monitor_brief import review_events

    issuer = TrackedIssuer("FICT", "0000000123", "Company", "saved_research")
    today = date(2026, 12, 15)
    filing = FilingSource("id", "10-Q", "2026-09-30", "2026-12-09", "2026-12-15T01:20:10Z", "https://www.sec.gov/")
    def catalyst(state, day):
        return SimpleNamespace(event_type="earnings", effective_at=day, evidence_state=state, title="Results",
                               retrieved_at="2026-12-01", published_at="2026-11-30", source_ref="IR calendar")

    follow = FilingFollowUps(note_status="available", journal_due="2026-12-17",
             catalysts=(catalyst("supported", "2026-12-16"), catalyst("still_blocked", "2026-12-17")),
             outcomes=(SimpleNamespace(reviewed_at="2026-12-15T01:00:00Z", outcome_state="mixed",
                                       summary="New data", source_ref="Reports"),))
    rows = [(issuer, FilingInboxRow(issuer, "one_saved_filing", current=filing), follow)]
    updates = {(issuer.ticker, issuer.sec_cik): FilingUpdates(periodic=(filing,))}
    recent, upcoming = review_events(rows, updates, today=today, days=7)
    assert [e.category for e in recent] == ["Outcome", "Filing"]
    assert [e.category for e in upcoming] == ["Earnings", "Review"]
    assert [e.day.day for e in upcoming] == [16, 17]
    assert [e.category for e in review_events(rows, updates, today=today, days=1)[0]] == ["Outcome"]
    assert review_events(rows, updates, today=date(2026, 12, 8), days=30)[0] == ()
    assert review_events(rows, updates, today=date(2027, 1, 20), days=30) == ((), ())


def test_summary_escapes_company_and_requires_exact_matching_cik():
    from datetime import date
    from src.monitor_brief_ui import watchlist_html
    from src.personal_research_list import FilingFollowUps, FilingInboxRow, TrackedIssuer
    issuer = TrackedIssuer("FICT", "0000000123", "<i>name</i>", "saved_research")
    rows = [(issuer, FilingInboxRow(issuer, "no_saved_filing"), FilingFollowUps())]
    html = watchlist_html(rows, {}, {("FICT", "0000000345"): {"close": 9999}}, today=date(2026, 12, 15))
    assert "&lt;i&gt;name&lt;/i&gt;" in html and "<i>" not in html and "9999" not in html
    assert "Save a baseline" in html
    assert "1 not yet checked" in html and "Open Latest filings and prices" in html
    assert "with new filings" not in html and "source issues" not in html


def test_successful_checks_do_not_establish_a_saved_filing_baseline():
    from datetime import date
    from src.monitor_brief_ui import watchlist_html
    from src.personal_research_list import (
        FilingFollowUps, FilingInboxRow, FilingUpdates, SavedFilingInventory, TrackedIssuer,
    )

    issuer = TrackedIssuer("FICT", "0000000123", "Company", "saved_research")
    key = issuer.ticker, issuer.sec_cik
    checks = {key: dict(filing_status="checked", price_status="checked")}
    for evidence in (
        FilingInboxRow(issuer, "no_saved_filing"),
        FilingInboxRow(issuer, "one_saved_filing"),  # Annual review alone has no SEC submissions cutoff.
        FilingInboxRow(issuer, "unavailable", saved_inventory=SavedFilingInventory(unavailable=True)),
    ):
        html = watchlist_html([(issuer, evidence, FilingFollowUps())], {key: FilingUpdates()}, checks,
                              today=date(2026, 12, 15))
        assert "1 checked" in html and "1 without a verified filing baseline" in html
        assert "Workbench snapshot" in html and "with new filings" not in html
        assert "not yet checked" not in html and "source issues" not in html


def test_partial_watchlist_keeps_verified_changes_and_distinguishes_deferred_checks():
    from datetime import date
    from src.monitor_brief_ui import watchlist_html
    from src.personal_research_list import (
        FilingFollowUps, FilingInboxRow, FilingSource, FilingUpdates, SavedFilingInventory, TrackedIssuer,
    )

    rows, checks = [], {}
    for i, states in enumerate((("checked", "checked"), ("checked", "stale"), ("unavailable", "not_attempted"),
                                ("not_attempted", "not_attempted"), None)):
        issuer = TrackedIssuer(f"TEST{i}", f"{i+1:010d}", "Company", "saved_research")
        saved = SavedFilingInventory(dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik)) if i == 0 else SavedFilingInventory()
        evidence = FilingInboxRow(issuer, "one_saved_filing" if i == 0 else "no_saved_filing", saved_inventory=saved)
        rows.append((issuer, evidence, FilingFollowUps(journal_due="2026-12-15" if i == 4 else "")))
        if states:
            checks[issuer.ticker, issuer.sec_cik] = dict(filing_status=states[0], price_status=states[1])
    filing = FilingSource("id", "10-Q", "2026-09-30", "2026-12-09", "2026-12-15T01:20:10Z", "https://www.sec.gov/")
    updates = {("TEST0", "0000000001"): FilingUpdates(periodic=(filing,))}
    html = watchlist_html(rows, updates, checks, today=date(2026, 12, 15))
    assert "5 tracked" in html and "1 checked" in html and "1 not yet checked" in html
    assert "1 deferred" in html and "1 with source issues" in html and "1 with older closes" in html
    assert "4 without a verified filing baseline" in html and "1 with new filings" in html
    assert "1 review due" in html and "Open Latest filings and prices" in html

    issuer, evidence, follow = rows[0]
    other = SavedFilingInventory(dict(ticker=issuer.ticker, sec_cik="0000000999"))
    for row, status in ((replace(evidence, saved_inventory=other), checks), (evidence, {})):
        html = watchlist_html([(issuer, row, follow)], updates, status, today=date(2026, 12, 15))
        assert "with new filings" not in html and "New filing" not in html


def test_period_and_journal_navigation_do_not_contact_providers(tmp_path, monkeypatch):
    from src import personal_filing_check
    from datetime import datetime, timedelta, timezone

    def unexpected(*args, **kwargs):
        raise AssertionError("Opening a brief must be offline")
    monkeypatch.setattr(personal_filing_check, "fetch_sec_json_receipt", unexpected)
    monkeypatch.setattr(personal_filing_check, "fetch_online_company_prices", unexpected)
    due = str(datetime.now(timezone.utc).date() + timedelta(days=3))
    issuer = _schedule(tmp_path, due)
    app = _app(tmp_path)
    app.session_state["monitor-brief:local"] = True
    app.run()
    assert not app.exception
    assert any(due in t.value and "Review thesis" in t.value for t in app.text)
    for option in ("Weekly", "Monthly", "Daily"):
        app.radio(key="monitor-period:local").set_value(option)
        # AppTest does not return the client-side expander state with child events.
        app.session_state["monitor-brief:local"] = True
        app.run()
        assert app.radio(key="monitor-period:local").value == option
        assert not app.exception
    app.button(key="brief-notes:" + issuer.sec_cik).click()
    app.session_state["monitor-brief:local"] = True
    app.run()
    assert app.query_params["notes_cik"] == [issuer.sec_cik]


def test_first_visit_can_preview_shortlist_from_discover_without_starting_a_request(tmp_path, monkeypatch):
    from src import personal_setup

    folder = tmp_path / "data/local"
    folder.mkdir(parents=True)
    draft = folder / "initial_companies.json"
    draft.write_text('{"FICT":"0000001234"}')
    draft.chmod(0o600)
    def forbidden(*args, **kwargs):
        raise AssertionError("No implicit provider requests")
    monkeypatch.setattr(personal_setup, "check_initial_companies", forbidden)
    app = _app(tmp_path)
    app.session_state["personal-research-list"] = True
    app.run()
    assert not app.exception
    assert any(b.label == "Check shortlist with SEC" for b in app.button)
    assert not (tmp_path / "outputs").exists()


def test_research_brief_compares_saved_financial_peer_and_assumption_changes(tmp_path):
    from datetime import datetime, timezone
    from src.monitor_brief import saved_changes
    from src.personal_research_list import TrackedIssuer
    from test_online_research_context_store import context, save

    scope = dict(profile_key="local", ticker="FICT", sec_cik="0000001234")
    issuer = TrackedIssuer(scope["ticker"], scope["sec_cik"], "Fict", "saved_research")
    save(context(**scope), tmp_path, **scope)
    last = save(context(**scope, business_trend={"metrics": []}, scenario={"wacc": 0.09},
                        peer_read_through={"status": "not_requested"}), tmp_path, **scope)
    options = dict(project_root=tmp_path, today=datetime.now(timezone.utc).date(), days=7)
    after, first = saved_changes(issuer, "local", **options)
    assert "Financial evidence" in after.detail and "Peer valuation context" in after.detail
    assert "Scenario assumptions" in after.detail and first.detail == "First saved observation"
    assert after.query["research_snapshot"] == last["snapshot_id"]
    assert after.query["research_cik"] == issuer.sec_cik
    assert saved_changes(issuer, "default", **options) == ()


def _calculated_context(**changes):
    from src.online_research_tools import run_online_scenario
    from test_online_research_tools import context, parameters

    source = dict(context(), profile_key="local")
    model = run_online_scenario(source, dict(parameters(), **changes))
    assert model["status"] == "calculated"
    return dict(source, scenario=model, assumptions=model["assumptions"])


def test_monthly_brief_shows_only_matched_owner_assumptions_and_links_both_versions(tmp_path):
    from datetime import datetime, timezone
    from src.monitor_brief import saved_changes
    from src.personal_research_list import TrackedIssuer
    from test_online_research_context_store import save

    scope = dict(profile_key="local", ticker="FICT", sec_cik="0000001234")
    issuer = TrackedIssuer("FICT", scope["sec_cik"], "Fict", "saved_research")
    before = save(_calculated_context(), tmp_path, **scope)
    after = save(_calculated_context(wacc=.09, forecast_years=6), tmp_path, **scope)
    events = saved_changes(issuer, "local", project_root=tmp_path, today=datetime.now(timezone.utc).date(), days=30)
    change = events[0]
    assert "Hypothetical" in change.detail
    assert "WACC 10% → 9%" in change.detail and "Years 5 → 6" in change.detail
    assert "FCFF margin" not in change.detail
    assert change.query["research_snapshot"] == after["snapshot_id"]
    assert change.previous_query["research_snapshot"] == before["snapshot_id"]
    assert events[1].previous_query is None
    from src.personal_research_list import add_research_issuer
    add_research_issuer("local", "FICT", scope["sec_cik"], {}, project_root=tmp_path,
                        saved_snapshot_id=after["snapshot_id"])
    for prefix, target in (("brief-snapshot:", after), ("brief-previous:", before)):
        app = _app(tmp_path)
        app.session_state["monitor-brief:local"] = True
        app.run()
        assert not app.exception
        app.button(key=prefix + after["snapshot_id"]).click().run()
        assert not app.exception
        assert app.query_params["research_snapshot"] == [target["snapshot_id"]]
        assert app.query_params["section"] == ["valuation"]


def test_monitor_does_not_compare_unverified_or_incompatible_scenario_inputs():
    from copy import deepcopy
    from src.monitor_brief import assumption_changes

    original = _calculated_context()
    newer = _calculated_context(revenue_growth=.11)
    assert "Revenue growth 10% → 11%" in assumption_changes(original, newer)
    for field, value in (("profile_key", "default"), ("sec_cik", "0000005678"), ("ticker", "OTHER"),
                         ("source_revision", "b" * 64), ("input_identity", "c" * 64),
                         ("currency", "EUR"), ("status", "withheld")):
        altered = deepcopy(newer)
        altered["scenario"][field] = value
        assert not assumption_changes(original, altered)
    for value in (True, "0.1", 2.5, float("inf")):
        altered = deepcopy(newer)
        altered["scenario"]["assumptions"]["wacc"] = value
        assert not assumption_changes(original, altered)


def test_watchlist_routes_to_its_own_saved_valuation_and_never_borrows_older_context(tmp_path):
    from datetime import datetime, timezone
    from src.monitor_brief_ui import watchlist_html
    from src.personal_research_list import add_research_issuer, check_saved_filing_inbox, FilingFollowUps
    from test_online_research_context_store import save

    scope = dict(profile_key="local", ticker="FICT", sec_cik="0000001234")
    context = _calculated_context()
    first = save(context, tmp_path, **scope)
    issuer, = add_research_issuer("local", "FICT", scope["sec_cik"], {}, project_root=tmp_path,
                                  saved_snapshot_id=first["snapshot_id"])

    def view():
        row, = check_saved_filing_inbox("local", project_root=tmp_path)
        return watchlist_html([(issuer, row, FilingFollowUps())], {}, {}, today=datetime.now(timezone.utc).date())

    page = view()
    assert "Saved scenario" in page and "section=valuation" in page
    assert first["snapshot_id"] in page and first["saved_at"][:10] in page
    held = save(dict(context, scenario=None, assumptions=None, peer_read_through={"status":"withheld"}),
                tmp_path, **scope)
    page = view()
    assert "Peer comparison held" in page and held["snapshot_id"] in page
    assert "Saved scenario" not in page and first["snapshot_id"] not in page
    save(dict(context, scenario=None, assumptions=None, peer_read_through={"status":"not_requested"}),
         tmp_path, **scope)
    assert "section=valuation" not in view()


def test_brief_preserves_filing_date_and_identifies_an_earlier_check():
    from datetime import date
    from src.monitor_brief import review_events
    from src.personal_research_list import (
        FilingFollowUps, FilingInboxRow, FilingSource, FilingUpdates, SavedFilingInventory, TrackedIssuer,
    )

    issuer = TrackedIssuer("FICT", "0000000123", "Company", "saved_research")
    saved = SavedFilingInventory(dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik, observed_at="2026-12-12T01:00:00Z"))
    evidence = FilingInboxRow(issuer, "one_saved_filing", saved_inventory=saved)
    filing = FilingSource("id", "10-Q/A", "2026-09-30", "2026-12-09", "2026-12-11T01:20:10Z", "https://www.sec.gov/")
    rows = [(issuer, evidence, FilingFollowUps())]
    annual = replace(filing, accession="annual", form="10-K/A", filed="2026-12-10", period_end="2025-12-31")
    updates = {(issuer.ticker, issuer.sec_cik): FilingUpdates(periodic=(annual, filing))}
    recent, _ = review_events(rows, updates, today=date(2026, 12, 15), days=7)
    assert [(event.day, event.detail) for event in recent] == [
        (date(2026, 12, 10), "10-K/A · Earlier SEC check"),
        (date(2026, 12, 9), "10-Q/A · Earlier SEC check"),
    ]

    # The quarterly amendment also appears in the saved pair. Keep its exact route only once.
    from src.personal_research_list import filing_review_item
    saved = replace(evidence, status="exact_pair", current=filing, workbench_query={"pair": "saved"})
    item = filing_review_item(issuer, saved, FilingFollowUps(), updates=updates[issuer.ticker, issuer.sec_cik])
    assert item.new_filing is None and item.workbench_query == saved.workbench_query
    recent, _ = review_events([(issuer, saved, FilingFollowUps())], updates, today=date(2026, 12, 15), days=7)
    assert [(event.detail, event.query) for event in recent] == [
        ("10-K/A · Earlier SEC check", None), ("10-Q/A", saved.workbench_query),
    ]
