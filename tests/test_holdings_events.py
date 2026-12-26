"""Earnings dates are owner transcriptions, subject to verified position and filing checks."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_events as events
from src.holdings_profile import load_position_profile, save_positions
from src.personal_research_list import _json
from test_holdings_profile import _path
from test_holdings_review_ui import _NOW, _html
from test_online_filing_context import _filing, _inventory

pytest_plugins = ("test_holdings_review_ui",)
KEY = ("FICT", "0000001234")
LINK = "https://ir.fictional.example/releases/results.htm"


@pytest.fixture
def sheet(tmp_path, portfolio, monkeypatch):
    monkeypatch.setattr(events, "_now", lambda: _NOW)
    tracked, checks = portfolio
    for row in checks.values():
        row["last_split"] = None
    return load_position_profile("local", tracked, project_root=tmp_path)


def _event(key=KEY, offset=3):
    return events.Announcement(*key, "2026-11-30", str(_NOW.date() + timedelta(days=offset)),
                               "After close", "2026-12-01", LINK, _NOW.isoformat())


def test_explicit_updates_recheck_the_file_sheet_and_issuer(tmp_path, sheet, portfolio):
    file = _path(tmp_path).with_name(events._FILE)
    original = _path(tmp_path).read_bytes()
    assert events.announcements(tmp_path) == ({}, None) and not file.exists()
    events._save(tmp_path, sheet.revision, None, KEY, _event())
    assert file.stat().st_mode & 0o777 == 0o600
    rows, revision = events.announcements(tmp_path)
    assert rows == {KEY: _event()}
    second = sheet.positions[1].identity
    with pytest.raises(ValueError):
        events._save(tmp_path, sheet.revision, None, KEY, None)
    with pytest.raises(ValueError):
        events._save(tmp_path, sheet.revision, revision, second, _event())
    events._save(tmp_path, sheet.revision, revision, second, _event(second))
    _, revision = events.announcements(tmp_path)
    events._save(tmp_path, sheet.revision, revision, KEY, _event(offset=5))
    rows, revision = events.announcements(tmp_path)
    assert rows == {KEY: _event(offset=5), second: _event(second)}
    assert _path(tmp_path).read_bytes() == original
    before = file.read_bytes()
    current = save_positions("local", portfolio[0], sheet.positions[1:], as_of="2026-12-13",
                             project_root=tmp_path, revision=sheet.revision)
    for issued in (sheet, current):
        with pytest.raises(ValueError):
            events._save(tmp_path, issued.revision, revision, KEY, _event())
    assert file.read_bytes() == before
    events._save(tmp_path, current.revision, revision, second, None)
    assert events.announcements(tmp_path)[0] == {KEY: _event(offset=5)}


@pytest.mark.parametrize("bad", [
    {"source": "http://example.org/report"}, {"source": "https://www.sec.gov/Archives/edgar/data/444/123/a.htm"},
    {"source": "https://name:pass@example.org/report"}, {"source": "https://example.org/report?token=x"},
    {"source": "https://127.0.0.1/a"}, {"source": "https://ir.fictional.example/%2e%2e/report"},
    {"period": "2026-12-18"}, {"announced": "2026-12-16"}, {"session": "estimated"},
    {"report": "2026-12-14"}, {"report": "not-a-date"},
])
def test_invalid_date_or_source_never_qualifies(bad):
    with pytest.raises(ValueError):
        replace(_event(), **bad)


@pytest.mark.parametrize("damage", ("checksum", "future", "symlink", "permissions", "duplicate"))
def test_invalid_date_file_is_never_overwritten(tmp_path, sheet, damage):
    events._save(tmp_path, sheet.revision, None, KEY, _event())
    file = _path(tmp_path).with_name(events._FILE)
    if damage == "symlink":
        file.symlink_to(file.rename(file.with_suffix(".saved")))
    elif damage == "permissions":
        file.chmod(0o644)
    else:
        packet = json.loads(file.read_bytes())
        packet.pop("sha256")
        if damage == "duplicate":
            packet["dates"] *= 2
        else:
            packet["dates"][0]["recorded"] = (_NOW + timedelta(days=1)).isoformat()
        packet["sha256"] = "f"*64 if damage == "checksum" else sha256(_json(packet)).hexdigest()
        file.write_bytes(_json(packet))
    before = file.read_bytes()
    with pytest.raises(ValueError):
        events.announcements(tmp_path)
    with pytest.raises(ValueError):
        events._save(tmp_path, sheet.revision, None, KEY, _event())
    assert before == file.read_bytes()


def test_dates_use_eastern_calendar_and_already_filed_periods_take_precedence():
    day = _event(offset=0)
    assert events._market_day(datetime(2026, 12, 16, 2, tzinfo=timezone.utc)) == _NOW.date()
    assert events._status(day, _NOW.date(), None) == "Today"
    assert events._status(day, _NOW.date() + timedelta(days=1), None) == "Past date"
    earlier = replace(day, period="2025-12-31")
    assert events._status(earlier, _NOW.date(), _inventory([_filing()])) == "Period already filed"


def test_a_newer_period_cannot_substitute_for_the_exact_period_end():
    date = replace(_event(), period="2025-09-30")
    inventory = _inventory([_filing()])
    assert events._status(date, _NOW.date(), inventory) == "Later period on file"
    assert events._period_filing(date, inventory)[1] is None


@pytest.mark.parametrize("problem", ("amended", "tie", "missing", "two originals", "shared accession"))
def test_period_link_never_silently_selects_conflicting_filing_versions(problem):
    date = replace(_event(), period="2025-09-30")
    filing = _filing(date.period, "2025-10-29", "0000001234-25-000002", "10-Q")
    rows = [filing, _filing(), _filing("2026-03-31", "2026-04-26", "0000001234-26-000008", "10-Q")]
    if problem == "missing":
        filing["primaryDocument"] = ""
    elif problem == "shared accession":
        rows[1]["accessionNumber"] = filing["accessionNumber"]
    else:
        revision = _filing(date.period, "2025-11-26", "0000001234-25-000003",
                           "10-Q" if problem == "two originals" else "10-Q/A")
        rows.append(revision)
        if problem == "tie":
            rows.append(dict(revision, accessionNumber="0000001234-25-000004"))
    inventory = _inventory(rows)
    assert inventory["status"] == "inspection_only"
    state, anchor = events._period_filing(date, inventory)
    if problem == "amended":
        assert state == "Review amendment"
        assert anchor["form"] == "10-Q/A" and anchor["accession"] == revision["accessionNumber"]
    else:
        assert state == "Check filing versions" and anchor is None


def test_protected_profiles_do_not_read_or_write(tmp_path, sheet, monkeypatch):
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    with pytest.raises(ValueError):
        events.announcements(tmp_path)
    with pytest.raises(ValueError):
        events._save(tmp_path, sheet.revision, None, KEY, _event())
    assert not _path(tmp_path).with_name(events._FILE).exists()


def _monitor_with_events():
    import streamlit as st
    from test_holdings_review_ui import _monitor
    st.session_state["test_open"] = True
    st.session_state["hp-events"] = True
    _monitor()


def _open(root):
    app = AppTest.from_function(_monitor_with_events, default_timeout=20)
    app.session_state["test_root"] = str(root)
    app.run()
    assert not app.exception
    return app


def _summary(app):
    return next((n.proto.body for n in app.get("html") if "7 days · through" in n.proto.body), "")


def test_upcoming_windows_count_each_stock_once_and_drop_values_on_price_gaps(tmp_path, sheet, portfolio):
    revision = None
    for position, offset in zip(sheet.positions, (0, 6, 7, 30), strict=True):
        events._save(tmp_path, sheet.revision, revision, position.identity, _event(position.identity, offset))
        revision = events.announcements(tmp_path)[1]
    app = _open(tmp_path)
    assert any("Earnings exposure · 4 of 4" in e.label for e in app.expander)
    html = _summary(app)
    assert "27.16%" in html and "2 of 4 stocks · $383.00" in html
    assert "57.16%" in html and "3 of 4 stocks · $806.00" in html
    assert any("Provisional estimates" in c.value and "Weights use all stocks" in c.value for c in app.caption)
    assert "Today" in _html(app) and LINK in _html(app)
    portfolio[1][KEY]["price_status"] = "stale"
    app.run()
    assert not app.exception and "27.16%" not in _summary(app) and "$806.00" not in _summary(app)
    assert LINK in _html(app) and any("verified split history" in c.value for c in app.caption)


def test_form_reopens_without_fetches_and_edit_and_remove_leave_positions_untouched(tmp_path, sheet, portfolio):
    app = _open(tmp_path)
    assert "No date entered" in _html(app) and not _summary(app)
    original = _path(tmp_path).read_bytes()

    def enter(app, offset, button):
        next(d for d in app.date_input if d.label.startswith("Earnings release")).set_value(
            _NOW.date() + timedelta(days=offset))
        next(d for d in app.date_input if d.label == "Reported period ends").set_value(datetime(2026, 11, 30).date())
        next(d for d in app.date_input if d.label == "Announcement published").set_value(_NOW.date())
        next(s for s in app.selectbox if s.label == "Release timing (ET)").select("After close")
        next(f for f in app.text_input if f.label.startswith("Public issuer")).set_value(LINK)
        next(b for b in app.button if b.label == button).click().run()
        assert not app.exception and app.success

    enter(app, 2, "Save earnings date")
    assert any("1 of 4 holdings with upcoming dates" in e.label for e in app.expander)
    assert "8.58%" in _summary(app) and "After close" in _html(app)
    assert any("8.58% in 7 days (estimate)" in e.label for e in app.expander)
    app = _open(tmp_path)
    assert LINK in _html(app) and "1 of 4 stocks · $121.00" in _summary(app)
    enter(app, 12, "Replace earnings date")
    assert _summary(app).count("$121.00") == 1 and "2026-12-27" in _html(app)
    assert "No known releases in this window" in _summary(app) and "0.00%" not in _summary(app)
    next(b for b in app.button if b.label == "Remove earnings date").click().run()
    assert not app.exception and LINK not in _html(app) and not _summary(app)
    assert events.announcements(tmp_path)[0] == {}
    assert _path(tmp_path).read_bytes() == original


def test_zero_exposure_requires_dates_for_every_holding(tmp_path, sheet):
    for p in sheet.positions:
        revision = events.announcements(tmp_path)[1]
        events._save(tmp_path, sheet.revision, revision, p.identity, _event(p.identity, offset=30))
    summary = _summary(_open(tmp_path))
    assert summary.count("0 of 4 stocks · $0.00") == 2 and summary.count("0.00%") == 2


def test_calendar_keeps_a_past_sec_filing_separate_from_an_entered_date(tmp_path, sheet, monkeypatch):
    from src import holdings_review_ui
    from test_personal_filing_check import _current_filing

    verified = _inventory([_filing(), _current_filing(10, "2026-03-03", items="2.02")])
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {KEY: verified}, set()))
    events._save(tmp_path, sheet.revision, None, KEY, replace(_event(), period="2025-12-31"))
    app = _open(tmp_path)
    assert "Period already filed" in _html(app) and "8-K · 2026-03-03" in _html(app)
    assert "10-K · 2026-03-01" in _html(app) and verified["latest"]["annual"]["source_url"] in _html(app)
    assert any("0 of 4 holdings with upcoming dates" in e.label for e in app.expander)
    assert not _summary(app)
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {}, {KEY}))
    app.run()
    assert not app.exception and not _summary(app)
    assert LINK in _html(app) and "Check filings" in _html(app)
    assert any("0 of 4 holdings with upcoming dates" in e.label for e in app.expander)


def test_unverified_filing_excludes_only_the_affected_announcement(tmp_path, sheet, monkeypatch):
    from src import holdings_review_ui

    other = sheet.positions[1].identity
    for key in (KEY, other):
        events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], key, _event(key))
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {}, {KEY}))
    app = _open(tmp_path)
    assert "Check filings" in _html(app)
    assert "1 of 4 stocks · $262.00" in _summary(app)
    assert any("1 of 4 holdings with upcoming dates" in e.label for e in app.expander)
    damaged = {KEY: {"observed_at": _NOW.isoformat(), "status": "damaged"}}
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, damaged, set()))
    app.run()
    assert not app.exception and "1 of 4 stocks · $262.00" in _summary(app)


def _move(app):
    return next(t for t in app.text_input if t.label == "Move for each reporting stock (%)")


def _outcome(app):
    return next((n.proto.body for n in app.get("html") if "Simultaneous price changes" in n.proto.body), "")


@pytest.mark.parametrize("offset,published,reason", [
    (3, "2026-12-08", "Check release date"),
    (0, "2026-12-08", "Check release date"),
    (0, "2026-12-15", "Review saved release"),
])
def test_same_period_disclosure_withdraws_only_its_own_upcoming_exposure(
        tmp_path, sheet, monkeypatch, offset, published, reason):
    from src import holding_disclosures
    from test_holding_disclosures import _packet, URL
    from test_holdings_daily import _daily
    from test_holdings_review_ui import _open as overview

    for stock in sheet.positions[:2]:
        entry = replace(_event(stock.identity, offset), period="2026-09-30")
        events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], stock.identity, entry)
    original = events.announcements(tmp_path), _path(tmp_path).read_bytes()
    packet = _packet()  # Same stock, different period.
    monkeypatch.setattr(holding_disclosures, "read_private_preferences", lambda *a: {KEY[1]: packet})
    app = _open(tmp_path)
    app.selectbox(key="hp-event-window").select("Next 7 days").run()
    _move(app).set_value("-10").run()
    assert "−$38.30" in _outcome(app)
    packet.update(published=published, prior_end="2025-09-30", quote=None,
                  quarters=[dict(end=entry.period, eps=1, source=URL)])
    app.run()
    assert not app.exception and not _outcome(app)
    assert _summary(app).count("1 of 4 stocks · $262.00") == 2
    assert any("Earnings exposure · 1 of 4" in e.label for e in app.expander)
    assert reason in _html(app) and f"Disclosure · {published}" in _html(app) and URL in _html(app)
    _move(app).set_value("-10").run()
    assert "−$26.20" in _outcome(app) and "−$38.30" not in _outcome(app)
    closed = overview(tmp_path)
    agenda = _daily(closed)
    assert f"<strong>FICT</strong> · {reason}" in agenda
    assert "<strong>MOCK</strong> · Earnings" in agenda and agenda.count("</strong> · Earnings ") == 1
    assert (events.announcements(tmp_path), _path(tmp_path).read_bytes()) == original


def test_shared_closes_respect_early_shutdown_and_the_christmas_holiday(sheet):
    from src.holdings_events_ui import _shared_closes

    first, second, third, fourth = (p.identity for p in sheet.positions)
    active = {
        first: replace(_event(first, 9), session="During trading"),
        second: replace(_event(second, 9), session="Before open"),
        third: _event(third, 9),
        fourth: replace(_event(fourth, 13), session="Before open"),
    }
    cutoff = datetime(2026, 12, 24, 18, tzinfo=timezone.utc)
    assert _shared_closes(active, cutoff - timedelta(seconds=1)) == {
        "2026-12-24": (first, second), "2026-12-28": (third, fourth)}
    assert _shared_closes(active, cutoff) == {"2026-12-28": (third, fourth)}
    active[third] = _event(third, 10)  # No session on the holiday itself.
    assert not _shared_closes(active, cutoff)


def test_shared_close_joins_friday_and_monday_reports_without_guessing_unknown_times(tmp_path, sheet, portfolio):
    for stock, offset, timing in zip(sheet.positions, (3, 6, 6, 6),
                                     ("After close", "Before open", "Time not specified", "After close"), strict=True):
        entry = replace(_event(stock.identity, offset), session=timing)
        events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], stock.identity, entry)
    original = events.announcements(tmp_path)
    app = _open(tmp_path)
    assert "Shared first close" in _html(app)
    section = next(n.proto.body for n in app.get("html") if "Shared first close" in n.proto.body)
    assert "2026-12-21" in section and "FICT, MOCK" in section
    assert "SAMP" not in section and "TEST" not in section
    assert "$383.00" in section and "27.16%" in section
    app.selectbox(key="hp-event-window").select("Shared close 2026-12-21").run()
    _move(app).set_value("-10").run()
    assert not app.exception and "−$38.30" in _outcome(app)
    # The other two stocks remain in the denominator even when their timings differ.
    portfolio[1][sheet.positions[-1].identity].pop("last_split")
    app.run()
    section = next(n.proto.body for n in app.get("html") if "Shared first close" in n.proto.body)
    assert "FICT, MOCK" in section and "$383.00" not in section and "27.16%" not in section
    assert not _outcome(app) and events.announcements(tmp_path) == original


def test_later_period_flags_future_date_as_a_period_conflict_and_removes_shared_close(tmp_path, sheet, monkeypatch):
    from src import holdings_review_ui
    from test_holdings_daily import _daily

    other = sheet.positions[1].identity
    events._save(tmp_path, sheet.revision, None, KEY, replace(_event(), period="2025-09-30"))
    events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], other, _event(other))
    app = _open(tmp_path)
    assert "Shared first close" in _html(app)
    app.selectbox(key="hp-event-window").select("Shared close 2026-12-21").run()
    _move(app).set_value("-10").run()
    assert "−$38.30" in _outcome(app)
    inventory = _inventory([_filing()])
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {KEY: inventory}, set()))
    app.run()
    assert not app.exception and "Check earnings period · Later period on file" in _daily(app)
    assert "Check past earnings date" not in _daily(app)
    assert "Shared first close" not in _html(app) and not _outcome(app)
    assert "Shared close 2026-12-21" not in app.selectbox(key="hp-event-window").options
    assert "18.58%" in _summary(app)


def test_earnings_scenario_shows_concentration_on_nonreporting_stocks(tmp_path, sheet, portfolio):
    from src import holdings_alert_rules

    current = save_positions("local", portfolio[0], sheet.positions, as_of="2026-12-14", project_root=tmp_path)
    holdings_alert_rules.save_rules(tmp_path, current.revision, None, {"largest": "43"}, {})
    for p in sheet.positions[:2]:
        events._save(tmp_path, current.revision, events.announcements(tmp_path)[1], p.identity, _event(p.identity))
    app = _open(tmp_path)
    app.selectbox(key="hp-event-window").select("Shared close 2026-12-21").run()
    _move(app).set_value("-10").run()
    assert not app.exception and "TEST · 44.03%" in _outcome(app)
    assert "Newly above 43.00%" in _outcome(app)


def test_reporting_stocks_move_together_and_all_other_stocks_stay_flat(tmp_path, sheet):
    for p, offset in zip(sheet.positions[:3], (1, 1, 7), strict=True):
        events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], p.identity, _event(p.identity, offset))
    original = _path(tmp_path).read_bytes(), events.announcements(tmp_path)
    app = _open(tmp_path)
    assert not _outcome(app)
    app.selectbox(key="hp-event-window").select("Next 7 days").run()
    assert not app.exception and not _move(app).value
    assert any("FICT, MOCK" in c.value and "flat" in c.value for c in app.caption)
    _move(app).set_value("-10").run()
    html = _outcome(app)
    assert "Provisional" in html and "−$38.30" in html and "$1,371.70" in html and "−2.72%" in html
    assert "−$12.10" in html and "−$26.20" in html and "$423.00" in html and "$604.00" in html
    app.selectbox(key="hp-event-window").select("Next 30 days").run()
    assert not _outcome(app) and not _move(app).value
    _move(app).set_value("+5").run()
    assert "+$40.30" in _outcome(app)
    app.selectbox(key="hp-event-window").select("2026-12-22").run()
    _move(app).set_value("-100.01").run()
    assert not _outcome(app) and any("at most 100%" in w.value for w in app.warning)
    _move(app).set_value("-100").run()
    assert "−$423.00" in _outcome(app) and "$987.00" in _outcome(app)
    app.selectbox(key="hp-event-window").select("Off").run()
    assert not app.exception and not _outcome(app)
    assert original == (_path(tmp_path).read_bytes(), events.announcements(tmp_path))
    assert not _outcome(_open(tmp_path))


def test_event_moves_reset_on_changed_evidence_and_hide_on_price_gaps(tmp_path, sheet, portfolio, monkeypatch):
    from src import holdings_review_ui

    other = sheet.positions[1].identity
    for key in (KEY, other):
        events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], key, _event(key))
    app = _open(tmp_path)
    app.selectbox(key="hp-event-window").select("Next 7 days").run()
    _move(app).set_value("-10").run()
    assert "−$38.30" in _outcome(app)
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {}, {KEY}))
    app.run()
    assert not _outcome(app) and not _move(app).value
    _move(app).set_value("-10").run()
    assert "−$26.20" in _outcome(app)
    events._save(tmp_path, sheet.revision, events.announcements(tmp_path)[1], other, _event(other, 4))
    app.run()
    assert not _outcome(app) and not _move(app).value
    _move(app).set_value("-10").run()
    portfolio[1][KEY]["price_status"] = "stale"
    app.run()
    assert not app.exception and not _outcome(app)
    assert not any(s.key == "hp-event-window" for s in app.selectbox)


def test_calendar_distinguishes_past_announcements_from_exact_quarterly_filings(tmp_path, sheet, monkeypatch):
    from src import holdings_review_ui

    date = replace(_event(offset=0), period="2025-09-30")
    events._save(tmp_path, sheet.revision, None, KEY, date)
    monkeypatch.setattr(events, "_now", lambda: _NOW + timedelta(days=1))
    app = _open(tmp_path)
    assert any("1 past date without a matching filing" in e.label for e in app.expander)
    assert "Past date" in _html(app) and not _summary(app)
    verified = _inventory([_filing(), _filing(date.period, "2025-10-29", "0000001234-25-000002", "10-Q")])
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, {KEY: verified}, set()))
    app.run()
    assert not app.exception and not any("past date" in e.label for e in app.expander)
    assert "Period already filed" in _html(app) and "10-Q · 2025-10-29" in _html(app)
    assert verified["latest"]["quarterly"]["source_url"] in _html(app) and not _summary(app)
