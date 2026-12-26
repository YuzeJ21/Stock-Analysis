"""One in-app agenda from the same private evidence as the drill-down panels."""
from dataclasses import replace
from datetime import timedelta

from src import holdings_alert_rules, holdings_events, holdings_kpi_review, holdings_review_ui
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_profile import load_position_profile, save_positions
from src.online_research_context_store import _snapshot
from src.research_thesis_journal import append_journal_entry
from test_holdings_events import KEY, _event
from test_holdings_fundamentals import _context
from test_holdings_intelligence import CHALLENGE, THESIS
from test_holdings_review_ui import _NOW, _html, _open


pytest_plugins = ("test_holdings_events",)


def _daily(app):
    return _html(app).split('<section aria-label="Daily research">')[-1].split("</section>")[0]


def _calendar(root, sheet):
    rev = None
    for pos, offset in zip(sheet.positions, (0, 6, 7, 30), strict=True):
        holdings_events._save(root, sheet.revision, rev, pos.identity, _event(pos.identity, offset))
        rev = holdings_events.announcements(root)[1]


def _coverage(app):
    return next(n.proto.body for n in app.get("html") if "Portfolio research coverage" in n.proto.body)


def test_half_basis_point_rounds_to_the_same_weight_across_research_views(tmp_path, sheet, portfolio):
    from test_holdings_events import _open as open_events, _summary

    tracked, checks = portfolio
    positions = (replace(sheet.positions[0], shares=8001), *sheet.positions[1:])
    current = save_positions("local", tracked, positions, as_of="2026-12-14", project_root=tmp_path)
    for p, price in zip(positions, (100, 300000, 133300, 50000), strict=True):
        key = p.identity
        check = checks[key]
        check["close"] = price
        check["closes"] = [(d, price) for d, _ in check["closes"]]
        if key != KEY:
            check["filing_success_at"] = _NOW.isoformat()
    holdings_events._save(tmp_path, current.revision, None, KEY, _event())
    app = open_events(tmp_path)
    assert "40.00%" in _coverage(app)
    assert "1 of 4 holdings to review · 40.00% of stock value" in _daily(app)
    assert "SEC gaps · 1 of 4 · 40.00% by value" in _daily(app)
    assert "40.00%" in _summary(app) and "40.01%" not in _html(app)


def test_incomplete_and_expired_sec_checks_share_one_dated_exposure_across_overview(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    for check in checks.values():
        check["filing_success_at"] = (_NOW - timedelta(hours=24)).isoformat()
    checks[KEY]["filing_comparison_incomplete"] = True
    other = sheet.positions[1].identity
    checks[other]["filing_success_at"] = (_NOW - timedelta(hours=24, seconds=1)).isoformat()
    app = _open(tmp_path)
    assert "SEC checks</small><strong>2/4" in _coverage(app)
    assert "Comparison incomplete" in _coverage(app) and "Over 24h old" in _coverage(app)
    body = _daily(app)
    assert "SEC gaps · 2 of 4 · 27.16% by value (estimate)" in body
    assert "Comparison incomplete · FICT" in body and "Over 24h old · MOCK" in body
    assert "0 of 4 holdings to review" in body
    checks[other]["price_status"] = "stale"
    app.run()
    assert "SEC gaps · 2 of 4" in _daily(app) and "by value" not in _daily(app)
    checks[other].update(price_status="checked", filing_success_at=_NOW.isoformat())
    checks[KEY]["filing_comparison_incomplete"] = False
    app.run()
    assert "SEC gaps" not in _daily(app) and "SEC checks</small><strong>4/4" in _coverage(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet


def test_research_coverage_excludes_retained_checks_and_unheld_or_reassigned_names(tmp_path, sheet, portfolio,
                                                                                  monkeypatch):
    tracked, checks = portfolio
    for row in checks.values():
        row["filing_success_at"] = _NOW.isoformat()
    checks["MOCK", "0000009999"] = dict(filing_status="unavailable")
    second = sheet.positions[1].identity
    checks[second]["filing_success_at"] = (_NOW + timedelta(seconds=1)).isoformat()
    current = save_positions("local", tracked, sheet.positions[:-1], project_root=tmp_path, as_of="2026-12-14")
    snapshot = _snapshot(_context())
    monkeypatch.setattr(holdings_review_ui, "_apply_prior_filing_checks",
                        lambda *a, **k: ({KEY: snapshot["context"]["filing_inventory"]}, {KEY}))
    app = _open(tmp_path)
    assert "SEC checks</small><strong>1/3" in _coverage(app)
    assert "SEC gaps · 2 of 3 · 47.52% by value" in _daily(app)
    assert "(estimate)" not in _daily(app) and "TEST" not in _daily(app)
    assert "Comparison incomplete · FICT" in _daily(app) and "Check needed · MOCK" in _daily(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_same_holding_counts_once_across_signals_and_opens_detail_without_writes(tmp_path, sheet, portfolio,
                                                                                monkeypatch):
    _calendar(tmp_path, sheet)
    tracked, checks = portfolio
    keys = tuple(p.identity for p in sheet.positions)
    holdings_kpi_review._save(tmp_path, keys, {KEY: "revenue"}, None, rules={KEY: ("Quarter above", "120")})
    saved = {KEY: _snapshot(_context())}
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: (saved, {}, set()))
    journal = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    append_journal_entry(journal, THESIS)
    append_journal_entry(journal, replace(CHALLENGE, source="Issuer", source_ref="Annual report",
                                           source_published_at=THESIS.recorded_at))
    original = journal.read_bytes()
    app = _open(tmp_path)
    body = _daily(app)
    assert "Daily research · 2026-12-15 ET" in body and "2 of 4 holdings" in body
    assert "27.16% of stock value (estimate)" in body
    assert body.count("<strong>FICT</strong>") == 1 and "New conflicting evidence" in body
    assert "KPI threshold met" in body and "Earnings today" in body and "2026-12-21" in body
    assert "2026-12-22" not in body and CHALLENGE.summary not in body
    app.button(key="hp-daily-intelligence").click().run()
    assert not app.exception and any(CHALLENGE.summary in t.value for t in app.text)
    assert _daily(app) == body
    app.button(key="hp-daily-events").click().run()
    assert not app.exception and "7 days · through" in _html(app)
    checks[KEY]["price_status"] = "stale"
    app.run()
    assert not app.exception and "27.16%" not in _daily(app) and "Earnings today" in _daily(app)
    assert "FICT" in _daily(app) and "Price checks" in _daily(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet
    assert journal.read_bytes() == original


def test_portfolio_limits_stay_separate_and_failed_checks_do_not_look_clear(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    profile = save_positions("local", tracked, sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    holdings_alert_rules.save_rules(tmp_path, profile.revision, None, {"largest": "30", "top_two": "90"},
                                    {KEY: (None, "25")})
    app = _open(tmp_path)
    body = _daily(app)
    assert "Largest weight" in body and "42.84%" in body and "Top two weights" not in body
    assert "0 of 4 holdings" in body and "FICT P/E" in body and "Unavailable" in body
    assert "0.00% of stock value" not in body
    assert "No entered earnings dates" in body
    app.button(key="hp-daily-alerts").click().run()
    assert not app.exception and "Portfolio alert readings" in _html(app) and _daily(app) == body
    checks[KEY]["last_split"] = str(_NOW.date())
    app.run()
    assert not app.exception and "42.84%" not in _daily(app)
    assert "Unavailable" in _daily(app) and "Top two weights" in _daily(app)


def test_rollover_and_missing_calendar_do_not_turn_old_events_into_new_ones(tmp_path, sheet, portfolio, monkeypatch):
    _calendar(tmp_path, sheet)
    monkeypatch.setattr(holdings_events, "_now", lambda: _NOW + timedelta(hours=4))
    app = _open(tmp_path)
    assert "Daily research · 2026-12-15 ET" in _daily(app) and "Earnings today" in _daily(app)
    monkeypatch.setattr(holdings_events, "_now", lambda: _NOW + timedelta(hours=8))
    app.run()
    assert "Daily research · 2026-12-16 ET" in _daily(app) and "Earnings today" not in _daily(app)
    assert "2026-12-22" in _daily(app)
    monkeypatch.setattr(holdings_events, "announcements", lambda _: (_ for _ in ()).throw(ValueError("private")))
    app.run()
    assert not app.exception and "Earnings calendar unavailable" in _daily(app)
    assert "No entered earnings dates" not in _daily(app) and "2026-12-22" not in _daily(app)


def test_a_removed_issuer_leaves_the_agenda_but_its_private_evidence_survives(tmp_path, sheet, portfolio):
    _calendar(tmp_path, sheet)
    holdings_alert_rules.save_rules(tmp_path, sheet.revision, None, {}, {KEY: ("10", None)})
    calendar = holdings_events.announcements(tmp_path)
    settings = holdings_alert_rules.load_rules(tmp_path)
    before = _daily(_open(tmp_path))
    assert "FICT P/E" in before and "Earnings today" in before
    save_positions("local", portfolio[0], sheet.positions[1:], project_root=tmp_path, as_of="2026-12-14")
    after = _daily(_open(tmp_path))
    assert "1 of 3 holdings" in after and "FICT" not in after and "Earnings today" not in after
    assert holdings_events.announcements(tmp_path) == calendar
    assert holdings_alert_rules.load_rules(tmp_path) == settings


def test_daily_groups_open_filings_and_sheet_changes_per_issuer_and_keeps_deferrals_separate(
        tmp_path, sheet, portfolio, monkeypatch):
    from src import holdings_review_inbox
    from test_holdings_profile import _path
    from test_online_filing_context import _inventory

    stocks = sheet.positions
    tracked = portfolio[0]
    second = stocks[1].identity
    holdings_events._save(tmp_path, sheet.revision, None, KEY, _event())
    after = (replace(stocks[0], cost_basis=90), replace(stocks[1], cost_basis=95), *stocks[2:])
    current = save_positions("local", tracked, after, project_root=tmp_path, as_of="2026-12-14")
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {KEY: _inventory()}, set()))
    progress = _path(tmp_path).with_name(holdings_review_inbox._FILE)
    app = _open(tmp_path)
    body = _daily(app)
    assert "2 of 4 holdings to review · 27.16% of stock value" in body
    assert body.count("<strong>FICT</strong>") == 1 and "Earnings 2026-12-18" in body
    assert "1 open filing" in body and body.count("1 position edit") == 2
    assert "Cost basis" not in body and not progress.exists()
    app.button(key="hp-daily-review-inbox").click().run()
    assert not app.exception and not progress.exists()
    app.session_state["hp-review-inbox"] = True
    app.selectbox(key="hp-inbox-issuer").select(second).run()
    assert not app.exception and any("MOCK · Cost basis" in item.value for item in app.text)
    assert not any("FICT · Cost basis" in item.value for item in app.text)
    assert not any("10-K filed" in b.proto.label for b in app.get("link_button"))
    app.session_state["hp-review-inbox"] = True
    next(b for b in app.button if b.label == "Defer").click().run()
    assert not app.exception and "1 of 4 holdings to review · 8.58%" in _daily(app)
    assert "Deferred · MOCK (1)" in _daily(app)
    assert "1 open filing" in _daily(app) and "1 position edit" in _daily(app)
    saved = progress.read_bytes()
    reopened = _open(tmp_path)
    assert _daily(reopened) == _daily(app) and progress.read_bytes() == saved
    reopened.button(key="hp-daily-review-inbox").click().run()
    assert any("FICT · Cost basis" in item.value for item in reopened.text)
    assert reopened.selectbox(key="hp-inbox-issuer").value == ()
    reopened.session_state["hp-review-inbox"] = True
    reopened.radio(key="hp-inbox-state").set_value("Deferred").run()
    reopened.session_state["hp-review-inbox"] = True
    next(b for b in reopened.button if b.label == "Reopen").click().run()
    assert not reopened.exception and "Deferred ·" not in _daily(reopened)
    assert "2 of 4 holdings to review" in _daily(reopened)
    assert load_position_profile("local", tracked, project_root=tmp_path) == current


def test_corrupt_inbox_progress_reports_a_gap_without_exposing_or_overwriting_it(tmp_path, sheet):
    from src import holdings_review_inbox
    from test_holdings_profile import _path

    progress = _path(tmp_path).with_name(holdings_review_inbox._FILE)
    progress.write_bytes(b"untrusted private value")
    progress.chmod(0o600)
    _calendar(tmp_path, sheet)
    app = _open(tmp_path)
    assert "Review inbox unavailable" in _daily(app) and "Earnings today" in _daily(app)
    assert not any(b.key == "hp-daily-review-inbox" for b in app.button)
    assert "untrusted private" not in _html(app) and progress.read_bytes() == b"untrusted private value"


def test_common_price_gap_keeps_current_values_and_hides_a_false_last_session(tmp_path, sheet, portfolio):
    for row in portfolio[1].values():
        row["closes"].pop(-2)
    app = _open(tmp_path)
    html = _html(app)
    assert "$1,410.00" in html and "Last session at displayed shares" not in html
    assert "Largest impact" not in html and "consecutive" in _daily(app)


def test_unverified_history_withholds_the_daily_panel_and_all_its_controls(tmp_path, sheet):
    cache = tmp_path / "outputs/local/personal-research-lists/local.monitor.json.gz"
    cache.write_bytes(b"bad")
    cache.chmod(0o600)
    app = _open(tmp_path)
    assert "Daily research" not in _html(app)
    assert not any((b.key or "").startswith("hp-daily-") for b in app.button)
    assert cache.read_bytes() == b"bad"
