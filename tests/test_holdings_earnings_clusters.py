"""Five-session preflight across a synthetic holiday week and a changing private calendar."""
from dataclasses import replace
from datetime import date

from src import holdings_events as events, holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_earnings_clusters import _coverage, _gap, _linked_rule, windows
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_events import _event, _open
from test_holdings_expectations import ENTRY
from test_holdings_review_ui import _NOW, portfolio as portfolio

TITLE = "Check forecast gaps across five trading sessions"
SUMMARY = "Five-session earnings exposure"
DETAIL = "Forecasts for these releases"


def test_maximal_overlapping_windows_skip_holidays_and_completed_sessions():
    dates = {}
    for i, offset in enumerate((1, 7, 8, 14, 0, 9, 11, 30)):
        key = "STK" + chr(65+i), str(i+1).zfill(10)
        dates[key] = replace(_event(key, offset), session="Time not specified" if i == 5 else "Before open")
    ids = tuple(dates)
    groups, unknown = windows(dates, _NOW)
    assert [(g.start, g.through, g.keys) for g in groups] == [
        ("2026-12-16", "2026-12-22", ids[:2]), ("2026-12-22", "2026-12-29", ids[1:4])]
    assert unknown == [ids[5], ids[6]]
    dates[ids[2]] = replace(dates[ids[2]], report="2026-12-24", session="After close")
    assert windows(dates, _NOW)[0][1].keys == ids[1:4]


def test_plans_cannot_borrow_another_period_start_income_definition_or_issuer():
    identity = ENTRY.ticker, ENTRY.sec_cik
    active = {identity: replace(_event(identity), period=ENTRY.end)}
    link = journal.Link(*identity, "Test income", "Net income falls YoY.", ENTRY.start, ENTRY.end)
    rows = [ENTRY, replace(ENTRY, sec_cik="0000008888"), replace(ENTRY, ticker="REPL"),
            replace(ENTRY, start="2025-07-02", basis="Revenues")]
    matches = _coverage(rows, active, _NOW)[identity]
    assert matches == [rows[0], rows[-1]] and _gap(matches) == "No usable lock"
    assert _linked_rule(link, matches) == "Check start dates"
    assert _linked_rule(link, [replace(ENTRY, basis="ProfitLoss")]) == "Different income definition"
    assert _linked_rule(link, [replace(ENTRY, start="2025-07-02")]) == "Different start"
    assert not _coverage(rows, {identity: _event(identity)}, _NOW)


def _setup(root, portfolio, monkeypatch):
    for module in (events, journal, forecasts):
        monkeypatch.setattr(module, "_now", lambda: _NOW)
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=root)
    profile = save_positions("local", tracked, start.positions, as_of=start.as_of, project_root=root)
    ids = tuple(p.identity for p in profile.positions)
    period = "2026-09-19", "2026-12-18"
    for key, offset in zip(ids, (6, 7, 9, 8), strict=True):
        checks[key]["last_split"] = None
        timing = "Before open" if key != ids[3] else "Time not specified"
        entry = replace(_event(key, offset), session=timing, period=period[1])
        events._save(root, profile.revision, events.announcements(root)[1], key, entry)
    links = tuple(journal.Link(*k, "Private demand link", "Revenue falls YoY.", *period) for k in ids)
    plan = journal.save_plan(root, profile.revision, None, "Demand", "Would both lose sales?", links, "2027-02-15")
    forecasts._save(root, ids, None, ids[0], *period, "Revenues", "100", review_when="Below", review_usd="80")
    forecasts._save(root, ids, forecasts.expectations(root)[1], ids[0], *period, "NetIncomeLoss", "0")
    forecasts._save(root, ids, forecasts.expectations(root)[1], ids[1], *period, "NetIncomeLoss", "12")
    return profile, plan, ids


def test_calendar_to_exposure_to_original_test_and_unpriced_recheck(tmp_path, portfolio, monkeypatch):
    profile, plan, ids = _setup(tmp_path, portfolio, monkeypatch)
    original = forecasts.expectations(tmp_path), events.announcements(tmp_path)
    app = _open(tmp_path)
    assert not _table(app, SUMMARY)
    _widget(app.checkbox, TITLE).check().run()
    assert _table(app, SUMMARY) == [
        ["2026-12-21", "2026-12-28", "FICT, MOCK, SAMP", "57.16%", "30.00%", "18.58%"]]
    assert any("Timing unresolved" in w.value and "TEST" in w.value for w in app.text)
    assert "$0.00" in _table(app, DETAIL)[0][5]
    assert [row[-1] for row in _table(app, "Business tests across upcoming earnings")] == [
        "Below $80.00", "No matching lock", "No matching lock"]
    app.selectbox(key="hp-event-window").select("Five sessions from 2026-12-21").run()
    assert any("FICT, MOCK, SAMP." in t.value for t in app.caption)
    portfolio[1][ids[3]]["price_status"] = "stale"
    app.run()
    assert _table(app, SUMMARY)[0][-3:] == ["—", "—", "—"] and "$0.00" in _table(app, DETAIL)[0][5]
    _widget(app.button, "Review this shared question").click().run()
    assert not app.exception and _widget(app.selectbox, "Portfolio test").value == journal.reference(plan)
    assert journal.load_tests(tmp_path, profile, _NOW)[1] == {}
    assert (forecasts.expectations(tmp_path), events.announcements(tmp_path)) == original


def test_empty_lock_opens_only_the_requested_issuer_and_period_after_reverification(tmp_path, portfolio, monkeypatch):
    profile, plan, ids = _setup(tmp_path, portfolio, monkeypatch)
    original = forecasts.expectations(tmp_path)
    app = _open(tmp_path)
    _widget(app.checkbox, TITLE).check().run()
    _widget(app.button, "Prepare SAMP forecast ending 2026-12-18").click().run()
    assert not app.exception and app.selectbox(key="hp-expectation-issuer").value == ids[2]
    assert _widget(app.date_input, "Quarter ends").value == date(2026, 12, 18)
    assert _widget(app.date_input, "Quarter starts").value is None
    assert forecasts.expectations(tmp_path) == original
    entries, revision = events.announcements(tmp_path)
    events._save(tmp_path, profile.revision, revision, ids[2], None)
    assert forecasts._calendar_target(tmp_path, (profile.revision, entries[ids[2]]), profile, ids, original[0],
                                      _NOW.date(), set()) is None
