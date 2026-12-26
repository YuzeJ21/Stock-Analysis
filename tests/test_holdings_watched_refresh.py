"""The optional full refresh can check industry data for the exact active P/E watches only."""
from datetime import datetime, timedelta

import pytest

from src import holdings_alert_rules, holdings_refresh, holdings_review_ui, monitor_brief_ui
from src import online_sec_receipt, personal_filing_check, personal_refresh_store
from src.holdings_profile import load_position_profile
from src.online_research_context_store import list_research_contexts
from src.personal_refresh_store import load_refresh
from src.personal_research_list import load_research_list
from test_holdings_review_ui import _open
from test_personal_filing_check import AGENT, FICT, OTHER, SCOPE
from test_portfolio_refresh_action import _click, _save


pytest_plugins = ("test_portfolio_refresh_action",)
KEY = FICT.ticker, FICT.sec_cik
BUTTON = "Refresh portfolio + watched P/E"
ALL_HELD = "Refresh portfolio + P/E for all holdings"


def test_invalid_sec_configuration_can_be_corrected_before_first_refresh(tmp_path, panel, sources, monkeypatch):
    from src.online_research_tools_ui import SEC_AGENT_KEY

    _overview_clock(sources, monkeypatch)
    bad = "研究 synthetic@example.invalid"
    monkeypatch.setenv("SEC_USER_AGENT", bad)
    app = _open(tmp_path)
    contact = SEC_AGENT_KEY + ":entry"
    assert any("Before refreshing companies" in c.value for c in app.caption)
    assert app.text_input(key=contact).value == ""
    assert bad not in repr([w.value for w in app.warning])
    _click(app, ALL_HELD)
    assert not sources["calls"] and not list(tmp_path.rglob("*.monitor.json.gz"))
    app.text_input(key=contact).set_value("   ").run()
    assert not app.exception and not sources["calls"]
    app.text_input(key=contact).set_value(AGENT).run()
    assert not app.exception and not sources["calls"]
    assert not any("Before refreshing companies" in c.value for c in app.caption)
    assert "FICT financials · Saved" in _click(app)
    assert sources["calls"] and AGENT not in repr([c.value for c in app.caption])
    sources["calls"].clear()
    reopened = _open(tmp_path)
    assert reopened.text_input(key=contact).value == "" and not sources["calls"]


def _overview_clock(sources, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return sources["now"].astimezone(tz)

    for module in (holdings_review_ui, monitor_brief_ui, personal_filing_check, personal_refresh_store):
        monkeypatch.setattr(module, "datetime", Clock)


@pytest.fixture
def watched(tmp_path, panel, sources, monkeypatch):
    _overview_clock(sources, monkeypatch)
    sheet = _save(tmp_path, both=True)
    holdings_alert_rules.save_rules(tmp_path, sheet.revision, None, {}, {KEY: ("12", None)})
    calls = []

    def peer(ticker, state, *, expected_cik, refresh_requested, user_agent):
        assert refresh_requested is True and user_agent == AGENT
        calls.append((ticker, expected_cik))
        raise ValueError("private detail")

    monkeypatch.setattr(holdings_refresh, "get_online_peer_valuation", peer)
    app = _open(tmp_path)
    assert not calls and not sources["calls"]
    assert any(b.label == BUTTON for b in app.button)
    return app, sheet, calls


def test_refresh_and_reopen_after_a_second_confirmed_sheet_for_four_held_issuers(
        tmp_path, panel, sources, monkeypatch):
    from datetime import date, time

    from src import holdings_benchmarks, online_company_prices
    from src.holdings_events import _MARKET
    from src.holdings_profile import Position, save_positions
    from src.holdings_sessions import trailing_sessions
    from src.personal_research_list import TrackedIssuer
    from test_holdings_alerts import _open as alerts, _table, _title
    from test_holdings_benchmarks import _chart, _response
    from test_holdings_daily import _daily
    from test_holdings_review_ui import _html, _section
    from test_online_filing_context import _filing, _profile
    from test_personal_refresh_store import _track

    _overview_clock(sources, monkeypatch)
    for ticker, cik in (("SAMP", "0000007755"), ("TEST", "0000008755")):
        tracked = _track(tmp_path, TrackedIssuer(ticker, cik, "Synthetic company", "sec_directory"))
    sources["issuers"] = tracked
    sources["directory"] = {str(i): dict(ticker=s.ticker, cik_str=int(s.sec_cik), title=s.title)
                            for i, s in enumerate(tracked)}
    symbols = [i.ticker for i in tracked] + ["SPY", "QQQ"]
    # Move the direct quarter into the retained price window before the second sheet.
    accession = "0000001234-26-000004"
    quarter = _filing("2026-09-30", "2026-11-04", accession, "10-Q")
    sources["profile"] = dict(_profile([quarter, _filing()]), exchanges=["Nasdaq"])
    for concept in sources["facts"]["facts"]["us-gaap"].values():
        for fact in concept["units"]["USD"]:
            if fact.get("form") == "10-Q" and fact["end"] == "2025-09-30":
                fact.update(start=fact["start"].replace("2025", "2026"), end="2026-09-30",
                            filed="2026-11-04", fy=2026, accn=accession)
    # Exercise the real 90-close retention boundary for stocks and funds.
    sessions = trailing_sessions(sources["now"].date(), 95)

    def quote(url):
        sources["calls"].append(url)
        ticker = next(t for t in symbols if url == online_company_prices.price_source_url(t))
        now = sources["now"]
        chart = _chart(ticker)
        if ticker not in ("SPY", "QQQ"):
            chart["meta"].update(instrumentType="EQUITY", exchangeName="NMS", fullExchangeName="NasdaqGS")
        days = [d for d in sessions if d <= str(now.date())]
        chart["timestamp"] = [int(datetime.combine(date.fromisoformat(d), time(9, 30), _MARKET).timestamp())
                              for d in days]
        end = int(now.replace(hour=21).timestamp())
        close = 15 if now.day == 13 and ticker == "FICT" else 10
        prices = [10 + i % 3 if d < "2026-11-11" else 10 for i, d in enumerate(days)]
        prices[-1] = close
        chart["indicators"]["quote"] = [dict(open=[10] * len(days), high=[15] * len(days),
                                              low=[9] * len(days), close=prices, volume=[100] * len(days))]
        chart["meta"].update(currentTradingPeriod={"regular": dict(start=chart["timestamp"][-1], end=end)},
                             regularMarketTime=end, regularMarketPrice=close)
        return _response(chart, url)

    monkeypatch.setattr(online_company_prices, "_raw_fetch", quote)
    monkeypatch.setattr(holdings_benchmarks, "fetch_benchmark_prices", online_company_prices.fetch_benchmark_prices)
    sources["now"] = sources["now"].replace(day=12)
    positions = tuple(Position(i.ticker, i.sec_cik, n) for i, n in zip(tracked, (4, 3, 2, 1), strict=True))
    initial = save_positions("local", tracked, positions, project_root=tmp_path, as_of="2026-11-01")
    holdings_alert_rules.save_rules(tmp_path, initial.revision, None, {"largest": "40"}, {})
    settings = holdings_alert_rules.load_rules(tmp_path)
    app = alerts(tmp_path)
    assert not sources["calls"] and "1 unavailable" in _title(app)
    messages = _click(app)
    assert messages.count("SEC checked · Yahoo checked") == 4 and messages.count("Yahoo history saved") == 2
    assert "1 within limits" in _title(app) and "40.00%" in _table(app)
    sources["calls"].clear()
    sources["now"] = sources["now"].replace(day=13)
    _section(app, "Setup")
    app.date_input[0].set_value(sources["now"].date())
    next(f for f in app.text_input if f.label == "FICT shares").set_value("8")
    _click(app, "Confirm and save positions")
    current = load_position_profile("local", tracked, project_root=tmp_path)
    assert current.confirmed and current.as_of == "2026-11-13" and current.positions[0].shares == 8
    assert current.history[:-1] == initial.history
    _section(app, "Overview")
    assert not sources["calls"] and "1 unavailable" in _title(app)
    messages = _click(app)
    assert messages.count("SEC checked · Yahoo checked") == 4 and messages.count("Yahoo history saved") == 2
    assert "1 triggered" in _title(app)
    assert all(s in _daily(app) for s in ("66.67%", "Newly above", "Prices +10.00 pp", "Recorded shares +16.67 pp"))
    sources["calls"].clear()
    reopened = alerts(tmp_path)
    assert _daily(reopened) == _daily(app) and "Newly above" in _table(reopened)
    for session in (app, reopened):
        html = _html(session)
        assert "Recorded stock value · $100.00 → $180.00 (+$80.00)" in html
        assert "Prices on opening shares +$20.00" in html and "Share changes at last close +$60.00" in html
        assert "Largest impact · FICT +$40.00" in html
    reopened.session_state["hp-post-earnings"] = True
    reopened.run()
    assert not reopened.exception and any("4 of 4 holdings with saved results" in c.value for c in reopened.caption)
    reopened.checkbox(key="hp-post-contribution").check()
    reopened.session_state["hp-post-earnings"] = True
    reopened.run()
    assert not reopened.exception
    effects = next(n.proto.body for n in reopened.get("html") if "Portfolio moves after filings" in n.proto.body)
    assert effects.count("2026-11-03 → 2026-11-10") == 4 and effects.count("2026-11-01") == 8
    reopened.session_state["hp-post-earnings"] = True
    reopened.button(key="hp-post-valuation").click().run()
    assert not reopened.exception and reopened.radio(key="hp-section").value == "Valuation"
    assert reopened.selectbox(key="holdings-valuation:local:company").value == "FICT"
    assert "P/E changes across annual filings" not in _html(reopened)
    # A hypothetical price drop ties the two largest holdings. Returning to Overview must
    # still show the real threshold crossing, including the same share and price effects.
    _section(reopened, "Stress test")
    reopened.checkbox(key="hp-beta").check().run()
    assert not reopened.exception and "63-session beta trend" in _html(reopened)
    assert any("Displayed shares held fixed" in c.value for c in reopened.caption)
    reopened.selectbox(key="hp-beta-contributions").select("SPY").run()
    assert not reopened.exception and "Change in beta contributions vs SPY" in _html(reopened)
    for field in reopened.text_input:
        if field.label.endswith(" move (%)"):
            field.set_value("-75" if field.label == "FICT move (%)" else "0")
    reopened.run()
    assert not reopened.exception and "Back within limit 40.00%" in _html(reopened)
    assert f"1 of FICT, {tracked[1].ticker} (tied) · 33.33%" in _html(reopened)
    _section(reopened, "Overview")
    assert "1 triggered" in _title(reopened) and "Newly above" in _table(reopened)
    assert _daily(reopened) == _daily(app) and "Scenario concentration" not in _html(reopened)
    assert not sources["calls"] and holdings_alert_rules.load_rules(tmp_path) == settings
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_all_held_comparisons_need_no_alerts_and_only_retry_unfinished_research(tmp_path, sources, panel, monkeypatch):
    from test_portfolio_dashboard import _four_holdings

    tracked, profile = _four_holdings(tmp_path, sources, monkeypatch)
    original = holdings_alert_rules.load_rules(tmp_path)
    calls = []

    def peer(ticker, state, *, expected_cik, refresh_requested, user_agent):
        assert refresh_requested and user_agent == AGENT
        calls.append((ticker, expected_cik))
        raise ValueError("private diagnostic")

    monkeypatch.setattr(holdings_refresh, "get_online_peer_valuation", peer)
    app = _open(tmp_path)
    assert not calls and not sources["calls"] and not any(b.label == BUTTON for b in app.button)
    messages = _click(app, ALL_HELD)
    assert calls == [p.identity for p in profile.positions]
    assert messages.count("peer comparison held") == 4 and "private diagnostic" not in messages
    assert messages.count("Yahoo history saved") == 2 and len(sources["calls"]) == 15
    before = load_refresh("local", tracked, project_root=tmp_path)
    calls.clear()
    sources["calls"].clear()
    app.run()
    assert not calls and not sources["calls"]
    _click(app, "Retry financials + P/E · FICT, OTHER, SAMP, TEST")
    assert calls == [p.identity for p in profile.positions]
    assert load_refresh("local", tracked, project_root=tmp_path) == before
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
    assert holdings_alert_rules.load_rules(tmp_path) == original


def test_all_held_comparisons_stop_on_a_sale_and_exclude_watchlist_only_names(tmp_path, sources, watched):
    app, _, calls = watched
    _save(tmp_path, both=False)
    _click(app, ALL_HELD)
    assert not sources["calls"] and not calls
    assert not any(b.label == ALL_HELD for b in app.button)
    _click(app, BUTTON)
    assert calls == [KEY]


def test_opt_in_refresh_and_retry_use_only_the_bounded_watch_list(tmp_path, sources, watched):
    app, sheet, calls = watched
    messages = _click(app, BUTTON)
    assert calls == [KEY] and "private detail" not in messages
    assert "FICT financials · Partial" in messages and "peer comparison held" in messages
    assert "OTHER financials · Saved" in messages
    assert len(sources["calls"]) == len(set(sources["calls"])) == 9
    tracked = load_research_list("local", project_root=tmp_path)
    cache = load_refresh("local", tracked, project_root=tmp_path)
    sources["calls"].clear()
    app.run()
    assert not sources["calls"] and calls == [KEY]
    _click(app, "Retry financials + P/E · FICT")
    assert calls == [KEY, KEY] and len(sources["calls"]) == 4
    assert load_refresh("local", tracked, project_root=tmp_path) == cache
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet


def test_normal_refresh_has_no_peer_queries_even_with_saved_watches(sources, watched):
    app, _, calls = watched
    assert "FICT financials · Saved" in _click(app)
    assert len(sources["calls"]) == 9 and not calls


def test_retry_one_holding_preserves_unrelated_watched_and_fund_retries(sources, watched):
    app, _, calls = watched
    sources["fails"][OTHER.ticker] = 404
    sources["failed_fund"] = "QQQ"
    _click(app, BUTTON)
    assert calls == [KEY]
    sources["calls"].clear()
    sources["fails"].clear()
    _click(app, "Retry holdings · OTHER")
    assert calls == [KEY] and len(sources["calls"]) == 4
    assert not any(FICT.sec_cik in url or "QQQ" in url or "SPY" in url for url in sources["calls"])
    assert {b.label for b in app.button if b.label.startswith("Retry")} == {
        "Retry financials + P/E · FICT", "Retry QQQ only"}


def test_expired_sec_only_retries_the_held_issuer_past_24_hours(tmp_path, sources, watched):
    app, _, peers = watched
    start = sources["now"]
    sources["fails"][OTHER.ticker] = 404
    _click(app)
    sources["fails"].clear()
    sources["now"] = start + timedelta(seconds=1)
    _click(app, "Retry holdings · OTHER")
    tracked = load_research_list("local", project_root=tmp_path)
    sources["calls"].clear()
    sources["now"] = start + timedelta(hours=24)
    fresh = _open(tmp_path)
    assert not any(b.label.startswith("Retry holdings") for b in fresh.button)
    sources["now"] += timedelta(seconds=1)
    expired = _open(tmp_path)
    _, before = load_refresh("local", tracked, project_root=tmp_path)
    assert not personal_filing_check.incomplete_issuer_scope(before, today=sources["now"].date())
    assert not sources["calls"] and not peers
    assert [b.label for b in expired.button if b.label.startswith("Retry holdings")] == ["Retry holdings · FICT"]
    _click(expired, "Retry holdings · FICT")
    assert len(sources["calls"]) == 4 and not peers
    assert not any(OTHER.sec_cik in url or "QQQ" in url or "SPY" in url for url in sources["calls"])
    _, after = load_refresh("local", tracked, project_root=tmp_path)
    assert after[1] == before[1]
    assert after[0]["observed_at"] != before[0]["observed_at"]
    assert not any(b.label.startswith("Retry holdings") for b in expired.button)


@pytest.mark.parametrize("changed", ["new check", "position sheet"])
def test_held_retry_expires_when_the_monitor_history_or_position_sheet_changes(tmp_path, sources, watched, changed):
    app, _, calls = watched
    sources["fails"][FICT.ticker] = 404
    _click(app)
    retry = next(b for b in app.button if b.label == "Retry holdings · FICT")
    if changed == "new check":
        other = _open(tmp_path)
        _click(other, "Retry holdings · FICT")
        assert any(b.label == "Retry holdings · FICT" for b in other.button)
    else:
        _save(tmp_path, both=False)
    sources["calls"].clear()
    retry.click().run()
    assert not app.exception and not sources["calls"] and not calls


@pytest.mark.parametrize("change", ["threshold", "remove", "sold", "retry"])
def test_old_opt_in_click_never_runs_after_a_scope_change(tmp_path, sources, watched, change):
    app, sheet, calls = watched
    label = BUTTON
    if change == "retry":
        _click(app, BUTTON)
        sources["calls"].clear()
        calls.clear()
        label = "Retry financials + P/E · FICT"
    if change == "sold":
        from src.holdings_profile import save_positions
        save_positions("local", load_research_list("local", project_root=tmp_path), sheet.positions[1:],
                       as_of=sheet.as_of, project_root=tmp_path)
    else:
        revision = holdings_alert_rules.load_rules(tmp_path)[2]
        bands = {} if change == "remove" else {(OTHER.ticker, OTHER.sec_cik): ("5", None)}
        holdings_alert_rules.save_rules(tmp_path, sheet.revision, revision, {}, bands)
    _click(app, label)
    assert not calls and not sources["calls"]
    if change in ("sold", "remove"):
        assert not any(b.label == BUTTON for b in app.button)


def test_rule_change_during_the_facts_check_stops_industry_requests(tmp_path, watched, monkeypatch):
    app, sheet, calls = watched
    original = online_sec_receipt._fetch_raw

    def change(url, contact):
        if FICT.sec_cik in url and "companyfacts" in url:
            revision = holdings_alert_rules.load_rules(tmp_path)[2]
            holdings_alert_rules.save_rules(tmp_path, sheet.revision, revision, {}, {})
        return original(url, contact)

    monkeypatch.setattr(online_sec_receipt, "_fetch_raw", change)
    assert "Watched P/E settings changed" in _click(app, BUTTON)
    assert not calls and not list_research_contexts(**SCOPE, project_root=tmp_path)


def test_reject_peer_targets_outside_the_selected_holdings_before_source_access(tmp_path, sources):
    issuers = load_research_list("local", project_root=tmp_path)
    with pytest.raises(ValueError):
        holdings_refresh.refresh_holdings(issuers[:1], profile_key="local", project_root=tmp_path, user_agent=AGENT,
                                         peer_issuers=(issuers[-1],))
    assert not sources["calls"]


def test_matching_industry_observation_survives_reopen_and_supplies_a_dated_alert(tmp_path, monkeypatch):
    from src.holdings_pe_alerts import pe_reading
    from src.online_company_identity import present_sec_company_profile
    from src.online_peer_sources import _cache
    from src.personal_research_list import TrackedIssuer
    from test_holdings_valuation import PEER_NOW, _reference_inputs
    from test_personal_refresh_store import _track

    financial, packet, cik = _reference_inputs()
    issuer, = _track(tmp_path, TrackedIssuer("FICT", cik, "Synthetic company", "sec_directory"))
    subject = packet["issuers"][0]
    receipt = subject["profile"]
    receipt["payload"]["name"] = issuer.title
    financial["sec_listing_profile"] = present_sec_company_profile(receipt, cik)
    directory = dict(status="ready", payload={"0": dict(ticker=issuer.ticker, cik_str=int(cik))},
                     payload_sha256=financial["companyfacts_identity"]["association_payload_sha256"])
    prices = dict(subject["prices"], instrument_type="EQUITY")
    sources = {(issuer.ticker, cik): dict(prices=prices, submissions=receipt)}

    def peer(ticker, state, **kwargs):
        assert ticker == issuer.ticker and kwargs["expected_cik"] == cik
        return _cache(state, ticker, packet, None, PEER_NOW)

    monkeypatch.setattr(holdings_refresh, "get_online_peer_valuation", peer)
    monkeypatch.setattr(holdings_refresh, "_now", lambda: PEER_NOW)
    monkeypatch.setattr(holdings_refresh, "fetch_sec_json_receipt", lambda *a, **kw: directory)
    monkeypatch.setattr(holdings_refresh, "fetch_sec_online_research_view", lambda *a, **kw: financial)
    result, = holdings_refresh.refresh_holdings((issuer,), profile_key="local", project_root=tmp_path,
                                              user_agent=AGENT, peer_issuers=(issuer,), research_sources=sources)
    assert "industry references" in result.detail, result
    saves = list_research_contexts(profile_key="local", ticker=issuer.ticker, sec_cik=cik, project_root=tmp_path)
    last = prices["last_price_date"]
    check = dict(price_status="checked", currency="USD", price_url=prices["source_url"], last_split=None,
                 filing_status="checked", close=30, close_date=last, closes=[(last, 30)],
                 price_success_at=PEER_NOW.isoformat())
    hit, detail, url = pe_reading(issuer, saves, check, financial["filing_inventory"], PEER_NOW.date(),
                                  incomplete=False, lower=None, upper="29")
    assert hit is True and "30.00×" in detail and last in detail and "annual.htm" in url, detail
