"""Exercise the in-app alerts editor and Overview against a fictional private profile."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_alert_rules as rules, holdings_review_ui, personal_filing_check
from src.holdings_profile import load_position_profile, save_positions
from src.online_research_context_store import save_research_context
from src.personal_research_list import add_research_issuer
from test_holdings_profile import _path
from test_holdings_review_ui import _html
from test_holdings_valuation import PEER_NOW
from test_personal_research_list import search_session


pytest_plugins = ("test_holdings_events", "test_holdings_portfolio_valuation")


def _monitor_with_alerts():
    import streamlit as st
    from test_holdings_review_ui import _monitor
    st.session_state["test_open"] = True
    st.session_state["hp-alerts"] = True
    _monitor()


def _open(root):
    app = AppTest.from_function(_monitor_with_alerts, default_timeout=20)
    app.session_state["test_root"] = str(root)
    app.run()
    assert not app.exception
    return app


def _title(app):
    return next(e.label for e in app.expander if e.label.startswith("Portfolio alerts"))


def _set(app, **edits):
    for label, value in edits.items():
        next(t for t in app.text_input if t.label == label).set_value(value)
    next(b for b in app.button if b.label == "Save alert thresholds").click().run()
    assert not app.exception


def _table(app):
    return next((n.proto.body for n in app.get("html") if 'aria-label="Portfolio alert readings"' in n.proto.body), "")


def test_pe_shortcut_rechecks_exact_holding_and_never_carries_an_old_signal(tmp_path, basket, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return PEER_NOW.astimezone(tz)

    monkeypatch.setattr(holdings_review_ui, "datetime", Clock)
    stocks = basket["profile"].positions
    checks = deepcopy(basket["checks"])
    for stock in stocks:
        tracked = add_research_issuer("local", *stock.identity, search_session((*stock.identity, False)),
                                      project_root=tmp_path)
        checks[stock.identity].update(filing_success_at=PEER_NOW.isoformat(), price_success_at=PEER_NOW.isoformat())
    monkeypatch.setattr(personal_filing_check, "latest_refresh_status", lambda *a: checks)
    target = stocks[1]
    profile = save_positions("local", tracked, stocks, project_root=tmp_path, as_of=basket["profile"].as_of)
    save_research_context(basket["history"][target.identity][0]["context"], profile_key="local",
                          ticker=target.ticker, sec_cik=target.sec_cik, project_root=tmp_path)
    rules.save_rules(tmp_path, profile.revision, None, {}, {target.identity: ("11", None)})
    original = rules.load_rules(tmp_path)
    app = _open(tmp_path)
    assert "1 triggered" in _title(app)
    checks[target.identity]["filing_success_at"] = (PEER_NOW - timedelta(hours=25)).isoformat()
    next(b for b in app.button if b.label == "Review BBB valuation").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Valuation"
    assert app.selectbox(key="holdings-valuation:local:company").value == "BBB"
    assert any("BBB P/E · Unavailable" in t.value and "SEC check" in t.value for t in app.text)
    assert not any("Below 11×" in t.value for t in app.text)
    checks[target.identity]["filing_success_at"] = PEER_NOW.isoformat()
    app.run()
    assert not app.exception and any("BBB P/E · Review" in t.value and "Below 11×" in t.value for t in app.text)
    assert any(b.proto.label == "BBB annual filing" for b in app.get("link_button"))
    app.selectbox(key="holdings-valuation:local:company").select("AAA").run()
    assert not app.exception and not any("BBB P/E" in t.value for t in app.text)
    assert rules.load_rules(tmp_path) == original
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_alert_for_now_removed_holding_cannot_open_another_valuation(tmp_path, sheet, portfolio):
    tracked, _ = portfolio
    old = sheet.positions[-1]
    rules.save_rules(tmp_path, sheet.revision, None, {}, {old.identity: ("12", None)})
    app = _open(tmp_path)
    saved = save_positions("local", tracked, sheet.positions[:-1], as_of="2026-12-14", project_root=tmp_path)
    next(b for b in app.button if b.label == "Review TEST valuation").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Overview"
    assert any("Recheck the holding" in w.value for w in app.warning)
    assert not any(s.label == "Review valuation for" for s in app.selectbox)
    assert load_position_profile("local", tracked, project_root=tmp_path) == saved


def test_daily_and_alert_readings_explain_concentration_only_with_matching_prior_closes(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    old = sheet.positions
    for p in old:
        price = 150 if p == old[-1] else 100
        checks[p.identity].update(closes=[("2026-12-14", 100), ("2026-12-15", price)], close=price)
    save_positions("local", tracked, old, as_of="2026-12-14", project_root=tmp_path)
    current = save_positions("local", tracked, (*old[:-1], replace(old[-1], shares=8)), as_of="2026-12-15",
                             project_root=tmp_path)
    rules.save_rules(tmp_path, current.revision, None, {"largest": "40"}, {})
    app = _open(tmp_path)
    assert "Newly above" in _table(app) and "Prices +10.00 pp" in _table(app)
    assert _html(app).count("Recorded shares +16.67 pp") == 2
    checks[old[0].identity]["closes"].pop(0)
    app.run()
    assert "1 triggered" in _title(app) and "66.67%" in _table(app)
    assert "Recorded shares" not in _table(app) and "Newly above" not in _html(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_drawdown_alert_explains_partial_recovery_and_a_later_independent_decline(tmp_path, sheet, portfolio):
    from test_holdings_review_ui import _DAYS

    tracked, checks = portfolio
    current = save_positions("local", tracked, sheet.positions, as_of=_DAYS[0], project_root=tmp_path)
    rules.save_rules(tmp_path, current.revision, None, {"drawdown": "15"}, {})
    saved = rules.load_rules(tmp_path)

    def prices(last):
        for status in checks.values():
            path = [100] * (22 - len(last)) + last
            status.update(close=path[-1], closes=list(zip(_DAYS, path, strict=True)))

    prices([80, 85, 90])
    app = _open(tmp_path)
    assert "1 triggered" in _title(app) and "20.00%" in _table(app)
    assert "50.00% of the loss recovered" in _table(app)
    assert "Current drawdown −10.00%" in _table(app) and "+11.11% to recover" in _table(app)
    assert _html(app).count("50.00% of the loss recovered") == 2
    prices([80, 100, 110, 99])
    app.run()
    assert not app.exception and "1 triggered" in _title(app)
    assert f"Regained that high on {_DAYS[-3]}" in _table(app)
    assert f"Current drawdown −10.00% from {_DAYS[-2]}" in _table(app)
    assert "50.00% of the loss recovered" not in _html(app)
    prices([80, 100, 110, 110])
    app.run()
    assert "1 triggered" in _title(app) and "At the 21-session high" in _table(app)
    assert "to recover" not in _table(app)
    next(iter(checks.values()))["closes"].pop(4)
    app.run()
    assert not app.exception and "1 unavailable" in _title(app)
    assert "Regained that high" not in _html(app)
    assert rules.load_rules(tmp_path) == saved and load_position_profile("local", tracked, project_root=tmp_path) == current


def test_beta_alerts_compare_only_verified_endpoints_and_keep_the_current_hit(tmp_path, sheet, portfolio, monkeypatch):
    from test_holdings_beta import HISTORY

    tracked, checks = portfolio
    funds = {symbol: [(d, 100 + sign * (i % 5)) for i, d in enumerate(HISTORY)]
             for symbol, sign in (("SPY", 1), ("QQQ", -1))}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    old = sheet.positions
    for i, p in enumerate(old):
        prices = funds["SPY" if i < 2 else "QQQ"].copy()
        checks[p.identity].update(closes=prices, close=prices[-1][1])
    save_positions("local", tracked, old, as_of=HISTORY[-22], project_root=tmp_path)
    latest = save_positions("local", tracked, (replace(old[0], shares=11), *old[1:]),
                            as_of=HISTORY[-1], project_root=tmp_path)
    rules.save_rules(tmp_path, latest.revision, None, {"spy_beta": "0.15", "qqq_beta": "0.1"}, {})
    app = _open(tmp_path)
    assert "1 triggered" in _title(app) and "1 within limits" in _title(app)
    assert "Above only at latest close" in _table(app) and "Above only at earlier close" in _table(app)
    assert _html(app).count("Above only at latest close") == 2
    assert _table(app).count(HISTORY[-22]) == 2
    assert "Recorded shares +" in _table(app) and "Recorded shares −" in _table(app)
    funds["QQQ"].pop(6)
    app.run()
    assert not app.exception and "Above only at earlier close" not in _table(app)
    assert "Above only at latest close" in _table(app)
    checks[old[-1].identity]["closes"].pop(3)
    app.run()
    assert not app.exception and "1 triggered" in _title(app) and "1 within limits" in _title(app)
    assert "Above only" not in _table(app) and "Recorded shares" not in _table(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == latest


def test_stress_reranks_both_limits_without_changing_actual_alerts_or_shares(tmp_path, sheet, portfolio):
    tracked, _ = portfolio
    current = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    rules.save_rules(tmp_path, current.revision, None, {"largest": "42.84", "top_two": "72.84"}, {})
    saved = rules.load_rules(tmp_path)
    app = _open(tmp_path)
    assert "2 within limits" in _title(app)
    app.radio(key="hp-section").set_value("Stress test").run()
    for field in app.text_input:
        if field.label.endswith(" move (%)"):
            field.set_value("-90" if field.label.startswith("TEST ") else "0")
    app.run()
    assert not app.exception and "Scenario concentration" in _html(app)
    table = _html(app).split("Scenario concentration")[-1]
    assert "TEST · 42.84%" in table and "SAMP · 48.82%" in table
    assert "TEST + SAMP · 72.84%" in table and "SAMP + MOCK · 79.06%" in table
    assert table.count("Newly above") == 2
    next(t for t in app.text_input if t.label == "TEST move (%)").set_value("0").run()
    assert "Newly above" not in _html(app) and "Within limit" in _html(app)
    app.radio(key="hp-section").set_value("Overview").run()
    assert not app.exception and "2 within limits" in _title(app)
    assert rules.load_rules(tmp_path) == saved
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_limits_survive_reopening_and_clear_only_on_explicit_save(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    path = _path(tmp_path).with_name(rules._FILE)
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path)
    assert "Set thresholds" in _title(app) and not path.exists()
    _set(app, **{"Largest weight (%)": "20", "Top two weights (%)": "98", "FICT P/E below": "18"})
    assert "3 unavailable" in _title(app) and "Confirm the positions" in _table(app)
    assert _path(tmp_path).read_bytes() == original
    original_rules = path.read_bytes()
    _set(app, **{"FICT P/E above": "10"})
    assert any("lower P/E" in w.value for w in app.warning) and path.read_bytes() == original_rules
    current = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    reopened = _open(tmp_path)
    assert "1 triggered" in _title(reopened) and "1 within limits" in _title(reopened)
    assert "1 unavailable" in _title(reopened) and "TEST" in _table(reopened)
    assert "2026-12-15" in _table(reopened) and "20%" in _table(reopened)
    assert path.read_bytes() == original_rules
    next(iter(checks.values()))["price_status"] = "stale"
    reopened.run()
    assert "3 unavailable" in _title(reopened) and "0 triggered" in _title(reopened)
    _set(reopened, **{"Largest weight (%)": "", "Top two weights (%)": "", "FICT P/E below": ""})
    assert "Set thresholds" in _title(reopened) and not _table(reopened)
    assert rules.load_rules(tmp_path)[:2] == ({}, {})
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_damaged_alerts_leave_other_portfolio_research_available(tmp_path, sheet):
    path = _path(tmp_path).with_name(rules._FILE)
    path.write_bytes(b"private unreadable data")
    path.chmod(0o600)
    app = _open(tmp_path)
    assert any("alert settings could not be verified" in w.value for w in app.warning)
    assert "Portfolio research coverage" in _html(app) and not _table(app)
    assert not any(b.label == "Save alert thresholds" for b in app.button)
    assert path.read_bytes() == b"private unreadable data"


def test_real_overview_reads_only_watched_issuers_and_keeps_each_pe_check_independent(tmp_path, basket, monkeypatch):
    import socket

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return PEER_NOW.astimezone(tz)

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("Unexpected network access"))
    monkeypatch.setattr(holdings_review_ui, "datetime", Clock)
    checks = deepcopy(basket["checks"])
    for row in checks.values():
        row.update(filing_success_at=PEER_NOW.isoformat(), price_success_at=PEER_NOW.isoformat())
    monkeypatch.setattr(personal_filing_check, "latest_refresh_status", lambda *a: checks)
    stocks = basket["profile"].positions
    for stock in stocks:
        tracked = add_research_issuer("local", *stock.identity, search_session((*stock.identity, False)),
                                      project_root=tmp_path)
    profile = save_positions("local", tracked, stocks, project_root=tmp_path, as_of=basket["profile"].as_of)
    for stock in stocks[:2]:
        save_research_context(basket["history"][stock.identity][0]["context"], profile_key="local",
                              ticker=stock.ticker, sec_cik=stock.sec_cik, project_root=tmp_path)
    app = _open(tmp_path)
    _set(app, **{"AAA P/E above": "29", "BBB P/E below": "10", "Largest weight (%)": "45"})
    assert "2 triggered" in _title(app) and "1 within limits" in _title(app)
    assert "30.00×" in _table(app) and "10.00×" in _table(app)
    assert "Fixed annual EPS" in _table(app) and "−3.33%" in _table(app) and "(at close)" in _table(app)
    assert len([b for b in app.get("link_button") if "annual filing" in b.proto.label]) == 2
    checks[stocks[0].identity]["filing_status"] = "unavailable"
    checks[stocks[3].identity]["price_status"] = "stale"
    app.run()
    assert "2 unavailable" in _title(app) and "1 within limits" in _title(app)
    assert "30.00×" not in _table(app) and "10.00×" in _table(app)
    assert "−3.33%" not in _table(app) and "(at close)" in _table(app)
    checks[stocks[1].identity]["filing_success_at"] = (PEER_NOW - timedelta(hours=25)).isoformat()
    reopened = _open(tmp_path)
    assert "3 unavailable" in _title(reopened) and "10.00×" not in _table(reopened)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
