"""Exercise the private portfolio panel through Monitor without a live provider."""
from datetime import datetime, timedelta, timezone
import socket

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_benchmarks, holdings_review_ui, monitor_brief_ui, personal_filing_check
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_profile import Position, load_position_profile, save_positions
from src.online_company_prices import price_source_url
from src.personal_research_list import add_research_issuer, remove_research_issuer
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_personal_research_list import search_session


_NOW = datetime(2026, 12, 15, 22, tzinfo=timezone.utc)
_DAYS = [day.date().isoformat() for i in range(35, -1, -1)
         if (day := _NOW - timedelta(days=i)).weekday() < 5][-22:]


class _Clock(datetime):
    @classmethod
    def now(cls, tz):
        return _NOW.astimezone(tz)


def _monitor():
    from pathlib import Path
    from types import SimpleNamespace

    import streamlit as st
    from src.personal_research_list_ui import render_filing_inbox

    profile = st.session_state.get("test_profile", "local")
    if st.query_params.get("page") == "company-workbench":
        from src.dashboard import render_company_workbench
        context = SimpleNamespace(profile_key=profile, profile_label="Local", freshness_state="stale")
        render_company_workbench(None, context, {}, None)
    else:
        # AppTest does not retain the expanded state of a rerun-aware expander.
        if st.session_state.get("test_open"):
            st.session_state["holdings-review"] = True
        render_filing_inbox(st, profile, project_root=Path(st.session_state["test_root"]))


@pytest.fixture
def portfolio(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("Unexpected network request"))
    monkeypatch.setattr(holdings_review_ui, "datetime", _Clock)
    monkeypatch.setattr(monitor_brief_ui, "datetime", _Clock)
    monkeypatch.setattr(holdings_benchmarks, "_now", lambda: _NOW)
    for ticker, cik in (("FICT", "0000001234"), ("MOCK", "0000005678"),
                        ("SAMP", "0000007755"), ("TEST", "0000008755")):
        tracked = add_research_issuer("local", ticker, cik, search_session((ticker, cik, False)),
                                      project_root=tmp_path)
    checks = {}
    holdings = []
    for i, issuer in enumerate(tracked, start=1):
        holding = Position(issuer.ticker, issuer.sec_cik, i, 100)
        holdings.append(holding)
        closes = [(day, 90 + 10 * i + j) for j, day in enumerate(_DAYS)]
        checks[holding.identity] = dict(price_status="checked", filing_status="checked", currency="USD",
                                        price_url=price_source_url(issuer.ticker), close_date=_DAYS[-1],
                                        close=closes[-1][1], closes=closes)
    save_positions("local", tracked, tuple(holdings), project_root=tmp_path, as_of="2025-11-03", confirmed=False)
    monkeypatch.setattr(personal_filing_check, "latest_refresh_status",
                        lambda state, profile: checks if profile == "local" else {})
    return tracked, checks


def _open(tmp_path):
    app = AppTest.from_function(_monitor, default_timeout=20)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception and any(e.label == "Portfolio review" for e in app.expander)
    assert "hp-section" not in app.session_state and not app.get("download_button")
    app.session_state["test_open"] = True
    app.run()
    assert not app.exception
    return app


def _section(app, name):
    app.radio(key="hp-section").set_value(name).run()
    assert not app.exception and app.radio(key="hp-section").value == name


def _html(app):
    return "\n".join(node.proto.body for node in app.get("html") if "hp-review" in node.proto.body)


def test_monitor_opens_all_views_and_preserves_unconfirmed_positions(tmp_path, portfolio):
    tracked, _ = portfolio
    raw = "ticker,date,close\n" + "".join(f"SPY,{day},100\n" for day in _DAYS)
    holdings_benchmarks.import_benchmark_csv("SPY", raw.encode(), profile_key="local", project_root=tmp_path,
                                            today=_NOW.date(), source_url="https://stockanalysis.com/etf/spy/history/")
    app = _open(tmp_path)
    assert app.radio(key="hp-section").value == "Overview"
    assert any("unconfirmed positions as of 2025-11-03 · 4 holdings" in c.value for c in app.caption)
    assert "$1,410.00" in _html(app) and "+$410.00" in _html(app)
    assert [item.key for item in app.get("download_button")] == ["hp-export"]

    _section(app, "Performance")
    assert "Gap vs QQQ" in _html(app) and "Check benchmark prices" in _html(app)
    app.radio(key="hp-window").set_value("5")
    app.radio(key="hp-fund").set_value("SPY").run()
    assert not app.exception and f"{_DAYS[-6]} to {_DAYS[-1]}" in _html(app)
    assert "Gap vs SPY" in _html(app) and "Check benchmark prices" not in _html(app)
    assert "+$50.00" in _html(app)
    assert any("SPY · Stock Analysis external import" in c.value for c in app.caption)

    _section(app, "Stress test")
    assert "−$282.00" in _html(app) and "Daily return correlations" in _html(app)
    app.slider(key="hp-shock").set_value(10).run()
    assert not app.exception and "+$141.00" in _html(app)

    _section(app, "Financials")
    assert any("separate Workbench verification" in c.value for c in app.caption)
    assert any("Drivers to check" in m.value and all(i.ticker in m.value for i in tracked) for m in app.markdown)

    _section(app, "Valuation")
    company = app.selectbox(key="holdings-valuation:local:company")
    assert company.options == [i.ticker for i in tracked]
    assert any("P/E comparison held" in c.value for c in app.caption)
    next(n for n in app.number_input if n.label == "Base EPS (USD)").set_value(3.0)
    next(n for n in app.number_input if n.label == "Base P/E (×)").set_value(27.0).run()
    assert not app.exception and any("81.00" in m.value for m in app.markdown)
    app.selectbox(key=company.key).select(tracked[-1].ticker).run()
    assert not app.exception and all(n.value is None for n in app.number_input)

    _section(app, "Thesis")
    assert sum(c.value == "No saved thesis." for c in app.caption) == len(tracked)
    _section(app, "Setup")
    assert [f.value for f in app.text_input if f.label.endswith(" shares")] == ["1", "2", "3", "4"]
    assert app.button(key="holdings-refresh-benchmarks")
    assert not load_position_profile("local", tracked, project_root=tmp_path).confirmed
    next(b for b in app.button if b.label == "Confirm and save positions").click().run()
    assert not app.exception and load_position_profile("local", tracked, project_root=tmp_path).confirmed
    _section(app, "Overview")
    assert any("Confirmed positions as of 2025-11-03" in c.value for c in app.caption)


@pytest.mark.parametrize("status", ["existing", "first", "removed", "reassigned"])
def test_thesis_routes_to_exact_local_notes(tmp_path, portfolio, monkeypatch, status):
    from src import company_research_notes, dashboard, online_research_context_store
    from src import online_research_tools_ui, sec_research_review_ui

    for module in (company_research_notes, online_research_context_store, online_research_tools_ui,
                   sec_research_review_ui):
        monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(dashboard, "BASE_DIR", tmp_path)
    monkeypatch.setattr(dashboard, "search_sec_company_candidates", lambda *a, **k: pytest.fail("Unexpected lookup"))
    issuer = portfolio[0][-1]
    scope = CompanyNotesScope("local", issuer.ticker, issuer.sec_cik)
    journal = notes_paths(scope, project_root=tmp_path).journal
    thesis = entry("local", issuer.ticker)
    if status == "existing":
        append_journal_entry(journal, thesis)
    app = _open(tmp_path)
    _section(app, "Thesis")
    assert (thesis.summary in [t.value for t in app.text]) == (status == "existing")
    if status in {"removed", "reassigned"}:
        # A stale click must not silently target a different company using the ticker.
        remove_research_issuer("local", issuer.sec_cik, project_root=tmp_path)
        if status == "reassigned":
            add_research_issuer("local", issuer.ticker, "0000000999",
                                search_session((issuer.ticker, "0000000999", False)), project_root=tmp_path)
    app.button(key="hp-notes-" + issuer.sec_cik).click().run()
    assert not app.exception
    assert app.query_params == dict(mode=["research"], page=["company-workbench"], ticker=[issuer.ticker],
                                    section=["notes"], notes_cik=[issuer.sec_cik])
    blocked = status in {"removed", "reassigned"}
    assert any("Saved issuer notes are unavailable" in m.value for m in app.markdown) == blocked
    label = f"{issuer.ticker} · CIK {issuer.sec_cik} · Profile: local"
    assert any(label in c.value for c in app.caption) == (not blocked)
    assert journal.exists() == (status == "existing")


def test_one_damaged_snapshot_does_not_block_verified_issuers(tmp_path, portfolio):
    from src.online_research_context_store import save_research_context
    from test_holdings_fundamentals import _context
    from test_online_research_context_store import snapshot_path
    from test_verified_workbench_evidence import _other_issuer

    first, second = portfolio[0][:2]
    valid = _context()
    for issuer, context in ((first, valid), (second, _other_issuer(valid))):
        saved = save_research_context(context, profile_key="local", ticker=issuer.ticker,
                                      sec_cik=issuer.sec_cik, project_root=tmp_path)
        if issuer == second:
            snapshot_path(tmp_path, saved).write_text("{}")
    app = _open(tmp_path)
    _section(app, "Financials")
    assert any("MOCK · Could not verify the saved research" in w.value for w in app.warning)
    assert any("2025-09-30" in m.value and "0.89" in m.value for m in app.markdown)
    app.radio(key="holdings-financial-period:local").set_value("Fiscal year").run()
    assert not app.exception and any("2025-12-31" in m.value and "+25.00%" in m.value for m in app.markdown)
    _section(app, "Thesis")
    assert [b.key for b in app.button if b.key and b.key.startswith("hp-evidence-")] == [
        "hp-evidence-" + first.sec_cik]


@pytest.mark.parametrize("issue", ["expired", "missing", "mismatched"])
def test_incomplete_prices_suppress_totals_but_leave_other_holdings_available(tmp_path, portfolio, issue):
    tracked, checks = portfolio
    app = _open(tmp_path)
    assert "$1,410.00" in _html(app)
    key = tracked[-1].ticker, tracked[-1].sec_cik
    if issue == "expired":
        checks[key]["closes"] = checks[key]["closes"][:-10]
        checks[key]["close_date"], checks[key]["close"] = checks[key]["closes"][-1]
    elif issue == "missing":
        del checks[key]
    else:
        checks[key[0], "0000000999"] = checks.pop(key)
    app.run()
    assert not app.exception and "before basket totals are available" in _html(app)
    assert "$1,410.00" not in _html(app) and "$121.00" in _html(app)
    _section(app, "Performance")
    assert "Relative return" not in _html(app)
    _section(app, "Stress test")
    assert "−$282.00" not in _html(app) and "Daily return correlations" not in _html(app)


@pytest.mark.parametrize("target", ["default", "workspace", "commercial"])
def test_switching_out_of_private_mode_hides_panel_and_export(tmp_path, portfolio, monkeypatch, target):
    issuer = portfolio[0][0]
    add_research_issuer("default", issuer.ticker, issuer.sec_cik,
                        search_session((issuer.ticker, issuer.sec_cik, False)), project_root=tmp_path)
    app = _open(tmp_path)
    assert _html(app) and app.get("download_button")
    monkeypatch.setattr(holdings_review_ui, "load_position_profile", lambda *a, **k: pytest.fail("Private read"))
    if target == "default":
        app.session_state["test_profile"] = "default"
    elif target == "workspace":
        monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "workspace")
    else:
        monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    app.run()
    assert not app.exception and not any(e.label == "Portfolio review" for e in app.expander)
    assert not _html(app) and not app.get("download_button") and "hp-section" not in app.session_state
