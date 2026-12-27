"""The owner sees evidence coverage, not a synthetic score or portfolio advice."""

from dataclasses import replace
from datetime import timedelta

from src.holdings_profile import load_position_profile, save_positions
from src.online_research_context_store import _snapshot
from test_holdings_fundamentals import KEY, _amended, _context
from test_holdings_review_ui import _DAYS, _NOW, _html, _open
from test_portfolio_refresh_action import panel as panel, sources as sources, fund_sources as fund_sources

pytest_plugins = ("test_holdings_review_ui",)


def test_dashboard_joins_four_holdings_without_confirming_or_fetching(tmp_path, portfolio):
    tracked, checks = portfolio
    original = load_position_profile("local", tracked, project_root=tmp_path)
    for check in checks.values():
        check["filing_success_at"] = (_NOW - timedelta(hours=1)).isoformat()
    next(iter(checks.values()))["price_status"] = "stale"
    app = _open(tmp_path)
    html = _html(app)
    assert "Portfolio research coverage" in html
    assert "3/4" in html and "4/4" in html and "0/4" in html
    assert "Expired" in html and "Confirm positions" in [b.label for b in app.button]
    assert "Last session at displayed shares" not in html
    assert "No snapshot" in html and "No thesis" in html
    assert "Refresh my portfolio" in [b.label for b in app.button]
    app.button(key="hp-coverage-Setup").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Setup"
    assert original == load_position_profile("local", tracked, project_root=tmp_path)


def test_daily_impact_links_weights_to_portfolio_change_and_only_matching_funds(tmp_path, portfolio):
    from src.holdings_benchmarks import import_benchmark_csv

    _, checks = portfolio
    raw = "ticker,date,close\n" + "".join(f"SPY,{day},100\n" for day in _DAYS)
    import_benchmark_csv("SPY", raw.encode(), profile_key="local", project_root=tmp_path,
                         today=_NOW.date(), source_url="https://stockanalysis.com/etf/spy/history/")
    app = _open(tmp_path)
    panel = next(n.proto.body for n in app.get("html") if "Portfolio research coverage" in n.proto.body)
    assert f"Last session at displayed shares · {_DAYS[-2]} to {_DAYS[-1]}" in panel
    assert "+$10.00 (+0.71%)" in panel and "Largest impact · TEST +$4.00" in panel
    assert "vs SPY +0.71 pp" in panel and "vs QQQ" not in panel
    assert "42.84%" in panel and "$151.00" in panel and "Impact · USD" in panel
    # A missing previous close for just one holding invalidates the portfolio comparison.
    next(iter(checks.values()))["closes"].pop(-2)
    app.run()
    assert not app.exception and "Last session at displayed shares" not in _html(app)
    assert "Largest impact" not in _html(app)


def _two_closes(tmp_path, portfolio):
    tracked, checks = portfolio
    stocks = load_position_profile("local", tracked, project_root=tmp_path).positions
    for stock in stocks:
        end = 150 if stock == stocks[-1] else 100
        checks[stock.identity].update(closes=[(_DAYS[-2], 100), (_DAYS[-1], end)], close=end, last_split=None)
    return stocks


def test_last_session_separates_price_move_from_recorded_share_change(tmp_path, portfolio):
    tracked, checks = portfolio
    stocks = _two_closes(tmp_path, portfolio)
    # An older sheet sets the opening quantities, not the price date.
    save_positions("local", tracked, stocks, as_of=_DAYS[-6], project_root=tmp_path)
    after = (*stocks[:-1], replace(stocks[-1], shares=8))
    saved = save_positions("local", tracked, after, as_of=_DAYS[-1], project_root=tmp_path)
    app = _open(tmp_path)
    html = _html(app)
    assert "Recorded stock value · $1,000.00 → $1,800.00 (+$800.00)" in html
    assert "Prices on opening shares +$200.00" in html and "Share changes at last close +$600.00" in html
    assert "Largest impact · TEST +$400.00" in html  # separate fixed-share comparison
    assert "4 → 8" in html and "Stock value changes by holding" in html
    checks[stocks[0].identity].pop("last_split")
    app.run()
    assert not app.exception and "Recorded stock value" not in _html(app)
    assert "Portfolio research coverage" in _html(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == saved


def test_last_session_prices_exits_and_entries_and_requires_the_removed_stock(tmp_path, portfolio):
    tracked, checks = portfolio
    stocks = _two_closes(tmp_path, portfolio)
    save_positions("local", tracked, stocks[1:], as_of=_DAYS[-2], project_root=tmp_path)
    save_positions("local", tracked, stocks[:-1], as_of=_DAYS[-1], project_root=tmp_path)
    app = _open(tmp_path)
    html = _html(app)
    assert "Recorded stock value · $900.00 → $600.00 (−$300.00)" in html
    assert "Prices on opening shares +$200.00" in html and "Share changes at last close −$500.00" in html
    assert "4 → 0" in html and "0 → 1" in html
    checks[stocks[-1].identity]["closes"].pop(0)
    app.run()
    assert not app.exception and "Recorded stock value" not in _html(app)
    assert "Last session at displayed shares" in _html(app)
    assert any("including removed holdings" in c.value for c in app.caption)


def test_last_session_does_not_treat_cost_corrections_as_share_changes(tmp_path, portfolio):
    tracked, _ = portfolio
    stocks = _two_closes(tmp_path, portfolio)
    save_positions("local", tracked, stocks, as_of=_DAYS[-2], project_root=tmp_path)
    corrected = (*stocks[:-1], replace(stocks[-1], cost_basis=99))
    save_positions("local", tracked, corrected, as_of=_DAYS[-1], project_root=tmp_path)
    html = _html(_open(tmp_path))
    assert "Last session at displayed shares" in html and "Recorded stock value" not in html


def test_largest_influence_can_be_a_loss_and_can_tie(tmp_path, portfolio):
    _, checks = portfolio
    first, *_, last = checks.values()
    first["closes"][-2] = (_DAYS[-2], first["close"] + 4)
    app = _open(tmp_path)
    assert "Largest impact · FICT −$4.00, TEST +$4.00" in _html(app)
    last["closes"][-2] = (_DAYS[-2], last["close"] + 3)
    app.run()
    assert not app.exception and "Largest impact · TEST −$12.00" in _html(app)


def test_dashboard_keeps_annual_amendment_separate_from_quarter(tmp_path, portfolio, monkeypatch):
    from src import holdings_review_ui

    snapshot = _snapshot(_context())
    amended = _snapshot(_context(_amended))["context"]["filing_inventory"]
    monkeypatch.setattr(holdings_review_ui, "_saved_research",
                        lambda *a, **kw: ({KEY: snapshot}, {KEY: amended}, set()))
    app = _open(tmp_path)
    html = _html(app)
    assert "Quarter only" in html and "Both periods" not in html
    assert "No snapshot" in html
    app.button(key="hp-coverage-Financials").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Financials"


def test_dashboard_withholds_unverified_history_and_current_actions(tmp_path, portfolio):
    cache = tmp_path / "outputs/local/personal-research-lists/local.monitor.json.gz"
    cache.write_bytes(b"broken")
    cache.chmod(0o600)
    app = _open(tmp_path)
    assert "Portfolio research coverage" not in _html(app)
    assert not any("Refresh my portfolio" == b.label for b in app.button)
    app.radio(key="hp-section").set_value("Valuation").run()
    assert not app.exception and not any("Annual P/E across" in m.value for m in app.markdown)
    assert cache.read_bytes() == b"broken"


def test_valuation_monitor_explains_how_to_establish_missing_coverage(tmp_path, portfolio):
    app = _open(tmp_path)
    app.button(key="hp-coverage-Valuation").click().run()
    assert not app.exception and any("Annual P/E across saved closes" in m.value for m in app.markdown)
    assert any("two eligible closes" in c.value for c in app.caption)


def test_forward_cases_cross_inputs_only_within_the_selected_holding(tmp_path, portfolio):
    app = _open(tmp_path)
    app.button(key="hp-coverage-Valuation").click().run()
    for label, value in (("Bear EPS (USD)", 2.), ("Bear P/E (×)", 10.),
                         ("Bull EPS (USD)", 4.), ("Bull P/E (×)", 15.)):
        next(n for n in app.number_input if n.label == label).set_value(value)
    app.run()
    assert not app.exception
    grid = next(m.value for m in app.markdown if "EPS and P/E sensitivity" in m.value)
    assert "20.00 · Bear" in grid and "60.00 · Bull" in grid and "30.00" in grid and "40.00" in grid
    app.selectbox(key="holdings-valuation:local:company").select("MOCK").run()
    assert not app.exception and all(n.value is None for n in app.number_input)
    assert not any("EPS and P/E sensitivity" in m.value for m in app.markdown)


def test_stock_risk_is_independent_of_the_hypothetical_shock_and_updates_on_gaps(tmp_path, portfolio):
    _, checks = portfolio
    for status in checks.values():
        status["last_split"] = None
    # A four-share holding loses $20 while the other three gain $6 combined.
    last = list(checks.values())[-1]
    last["closes"][-2] = (_DAYS[-2], last["close"] + 5)
    app = _open(tmp_path)
    app.radio(key="hp-section").set_value("Stress test").run()
    assert not app.exception
    panel = next(n.proto.body for n in app.get("html") if "Stock risk over 21 sessions" in n.proto.body)
    assert "Provisional estimates" in panel and "TEST + SAMP" in panel
    assert "−$20.00" in panel and "−$14.00" in panel and "Volatility contribution" in panel
    assert "1 session below" in panel and "Gain to recover" in panel
    app.slider(key="hp-shock").set_value(-45).run()
    assert not app.exception and panel in _html(app)
    last["closes"].pop(-4)
    app.run()
    assert "Stock risk over 21 sessions" not in _html(app)
    assert "Gain to recover" not in _html(app)
    assert "Effective holdings" in _html(app) and "22 matching closes" in _html(app)


def test_benchmark_down_days_keep_funds_separate_and_require_the_full_stock_window(tmp_path, portfolio):
    from src.holdings_benchmarks import import_benchmark_csv

    _, checks = portfolio
    for status in checks.values():
        status["last_split"] = None
    for symbol, prices in (("SPY", [100] * 20 + [90, 81]), ("QQQ", [100, 95] + [95] * 20)):
        raw = "ticker,date,close\n" + "".join(f"{symbol},{day},{p}\n" for day, p in zip(_DAYS, prices, strict=True))
        import_benchmark_csv(symbol, raw.encode(), profile_key="local", project_root=tmp_path,
                             today=_NOW.date(), source_url=f"https://stockanalysis.com/etf/{symbol.lower()}/history/")
    app = _open(tmp_path)
    app.radio(key="hp-section").set_value("Stress test").run()
    assert not app.exception and "Stocks on SPY down days" in _html(app)
    assert any("Provisional estimates" in c.value and "fund fell" in c.value for c in app.caption)
    summary = next(n.proto.body for n in app.get("html") if "Benchmark down days" in n.proto.body)
    assert "2 of 21" in summary and "0 of 2" in summary and "−10.00%" in summary and "+10.72 pp" in summary
    def trend(symbol):
        return "".join(h.proto.body for h in app.get("html") if f"Trend on {symbol} down days" in h.proto.body)

    assert all(x in trend("SPY") for x in ("0 of 10", "2 of 10", "+10.72 pp", "TEST contribution",
                                           _DAYS[1], _DAYS[11], _DAYS[-1]))
    attribution = next(n.proto.body for n in app.get("html") if "Contributions to the gap vs SPY" in n.proto.body)
    assert all(x in attribution for x in ("FICT", "SAMP", "TEST", "MOCK", "+10.72 pp", "—", _DAYS[-1]))
    assert any("SPY · Stock Analysis external import" in c.value for c in app.caption)
    app.selectbox(key="hp-down-fund").select("QQQ").run()
    assert not app.exception and "Stocks on QQQ down days" in _html(app)
    detail = next(n.proto.body for n in app.get("html") if "Stocks on QQQ down days" in n.proto.body)
    assert _DAYS[1] in detail and _DAYS[-1] not in detail and "−5.00%" in detail
    assert all(f"{name} · pp" in detail for name in ("FICT", "MOCK", "SAMP", "TEST"))
    assert not trend("SPY") and trend("QQQ").count("0 of 10") == 2 and "−5.00%" not in trend("QQQ")
    assert "Contributions to the gap vs" not in _html(app)
    next(iter(checks.values()))["closes"].pop(-4)
    app.run()
    assert not app.exception and "Benchmark down days" not in _html(app)
    assert not trend("SPY") and not trend("QQQ")


def test_four_price_moves_use_the_same_sheet_and_clear_on_a_stale_close(tmp_path, portfolio):
    tracked, checks = portfolio
    original = load_position_profile("local", tracked, project_root=tmp_path)
    for status in checks.values():
        status["last_split"] = None
    app = _open(tmp_path)
    app.radio(key="hp-section").set_value("Stress test").run()
    for symbol, move in zip(("FICT", "MOCK", "SAMP", "TEST"), ("-10", "5", "0", "-2")):
        next(n for n in app.text_input if n.label == f"{symbol} move (%)").set_value(move)
    app.run()
    assert not app.exception
    panel = next(n.proto.body for n in app.get("html") if "Simultaneous price changes" in n.proto.body)
    assert "Provisional estimates" in panel and "−$11.08" in panel and "$1,398.92" in panel
    app.slider(key="hp-shock").set_value(-45).run()
    assert not app.exception and panel in _html(app)
    next(iter(checks.values()))["price_status"] = "stale"
    app.run()
    assert not app.exception and "Simultaneous price changes" not in _html(app)
    assert original == load_position_profile("local", tracked, project_root=tmp_path)


def test_overview_refresh_reopens_verified_statements_offline(tmp_path, panel, sources):
    app = _open(tmp_path)
    assert "No snapshot" in _html(app)
    next(b for b in app.button if b.label == "Refresh my portfolio").click().run()
    assert not app.exception and sources["calls"]
    assert "Both periods" in _html(app)
    sources["calls"].clear()
    reopened = _open(tmp_path)
    assert "Both periods" in _html(reopened) and not sources["calls"]
    assert any(e.label.startswith("Since my last portfolio review") for e in reopened.expander)
    reopened.radio(key="hp-section").set_value("Financials").run()
    assert not reopened.exception and any(e.label == "Choose a KPI for each holding" for e in reopened.expander)
    assert any(e.label == "Quarterly earnings changes" for e in reopened.expander)
    assert any(e.label == "Company operating metrics" for e in reopened.expander)
    assert any(e.label == "My quarterly expectations" for e in reopened.expander)
    assert not sources["calls"]


def _four_holdings(tmp_path, sources, monkeypatch):
    from datetime import datetime

    from src import holdings_review_ui, monitor_brief_ui, personal_filing_check, personal_refresh_store
    from src.holdings_profile import Position, save_positions
    from src.personal_research_list import TrackedIssuer
    from test_personal_refresh_store import _track

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return sources["now"].astimezone(tz)

    for module in (holdings_review_ui, monitor_brief_ui, personal_filing_check, personal_refresh_store):
        monkeypatch.setattr(module, "datetime", Clock)
    for i, ticker in enumerate(("SAMP", "TEST"), 2):
        issuer = TrackedIssuer(ticker, f"{7000 + i:010d}", f"Fixture {i}", "sec_directory")
        tracked = _track(tmp_path, issuer)
        sources["issuers"] += (issuer,)
        sources["directory"][str(i)] = dict(ticker=ticker, cik_str=int(issuer.sec_cik), title=issuer.title)
    rows = tuple(Position(i.ticker, i.sec_cik, 1, 7) for i in tracked)
    profile = save_positions("local", tracked, rows, project_root=tmp_path, as_of="2026-11-09")
    return tracked, profile


def test_four_holdings_refresh_together_then_reopen_with_one_changed_position(tmp_path, panel, sources, monkeypatch):
    from src.holdings_profile import Position
    from src.personal_refresh_store import monitor_cache_revision
    from src.personal_research_list import _list_directory

    tracked, profile = _four_holdings(tmp_path, sources, monkeypatch)
    rows = profile.positions
    app = _open(tmp_path)
    assert not sources["calls"]
    next(b for b in app.button if b.label == "Refresh my portfolio").click().run()
    assert not app.exception
    coverage = next(n.proto.body for n in app.get("html") if "Portfolio research coverage" in n.proto.body)
    assert coverage.count("4/4") == 3 and coverage.count("Both periods") == 4, coverage.split("</style>")[-1]
    assert len(sources["calls"]) == len(set(sources["calls"])) == 15
    assert profile == load_position_profile("local", tracked, project_root=tmp_path)
    sources["calls"].clear()
    with _list_directory(tmp_path) as directory:
        revision = monitor_cache_revision(directory, "local")
    changed = (Position(rows[0].ticker, rows[0].sec_cik, 2, 7), *rows[1:])
    save_positions("local", tracked, changed, project_root=tmp_path, as_of="2026-11-10",
                   revision=profile.revision, reviewed_cache=revision)
    reopened = _open(tmp_path)
    assert "$55.00" in _html(reopened) and _html(reopened).count("Both periods") == 4
    assert not sources["calls"]


def test_one_failed_holding_recovers_after_reopening_without_rechecking_the_other_three(
        tmp_path, panel, sources, monkeypatch):
    from src.holdings_refresh import _DIRECTORY
    from src.online_company_prices import price_source_url
    from src.personal_refresh_store import load_refresh
    from test_personal_filing_check import FICT, PROFILE
    from test_portfolio_refresh_action import _click

    tracked, profile = _four_holdings(tmp_path, sources, monkeypatch)
    sources["fails"]["FICT"] = 404
    app = _open(tmp_path)
    assert "secret error" not in _click(app)
    before = load_refresh("local", tracked, project_root=tmp_path)[1]
    assert _html(app).count("Both periods") == 3
    sources["calls"].clear()
    sources["fails"].clear()
    sources["now"] += timedelta(minutes=1)
    reopened = _open(tmp_path)
    assert not sources["calls"] and _html(reopened).count("Both periods") == 3
    label = "Retry holdings · FICT"
    assert label in [b.label for b in reopened.button]
    messages = _click(reopened, label)
    assert "FICT financials · Saved" in messages and "FICT · SEC checked · Yahoo checked" in messages
    assert sorted(sources["calls"]) == sorted([PROFILE, price_source_url("FICT"), _DIRECTORY,
                                              f"https://data.sec.gov/api/xbrl/companyfacts/CIK{FICT.sec_cik}.json"])
    after = load_refresh("local", tracked, project_root=tmp_path)[1]
    assert len(after[0]["_history"]) == 2 and after[0]["_history"][:1] == before[0]["_history"]
    assert after[1:] == before[1:]
    sources["calls"].clear()
    final = _open(tmp_path)
    final.session_state["hp-post-earnings"] = True
    final.run()
    assert not final.exception and not sources["calls"]
    assert any("4 of 4 holdings with saved results" in c.value for c in final.caption)
    assert _html(final).count("Both periods") == 4 and label not in [b.label for b in final.button]
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
