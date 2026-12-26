"""Exact regular closes around entered release times. Only synthetic issuers and prices."""
from datetime import date, datetime, timezone

import pytest

from src import holdings_events as events
from src.holdings_event_moves import event_moves
from src.holdings_profile import Position
from test_holdings_analytics import _check
from test_holdings_events import KEY, LINK, _open
from test_holdings_review_ui import _NOW, _html

pytest_plugins = ("test_holdings_events",)
STOCK = Position(*KEY, 5)
DAYS = [f"2026-12-{n:02d}" for n in (4, 7, 8, 9, 10, 11, 14, 15)]
BARS = list(zip(DAYS, (100, 110, 105, 113, 108, 120, 115, 121), strict=True))
FUNDS = {"SPY": [(d, 100 + i) for i, d in enumerate(DAYS)], "QQQ": [(d, 200 - i) for i, d in enumerate(DAYS)]}


def _quote(bars=None):
    return dict(_check(STOCK, list(BARS if bars is None else bars)), last_split=None)


def _moves(session="Before open", day=DAYS[1], *, status=None, funds=FUNDS, now=_NOW):
    return event_moves(STOCK, day, session, _quote() if status is None else status, funds,
                       positions_as_of="2025-01-01", now=now)


@pytest.mark.parametrize("timing", ["Before open", "During trading"])
def test_pre_close_uses_the_previous_close_and_exact_matched_fund_intervals(timing):
    first, fifth = _moves(timing)
    assert first.start == DAYS[0] and first.end == DAYS[1] and first.opening == 100 and first.closing == 110
    assert first.change == pytest.approx(10) and first.spy == pytest.approx(9) and first.qqq == pytest.approx(10.5)
    assert fifth.end == DAYS[5] and fifth.change == pytest.approx(20)
    assert fifth.spy == pytest.approx(15) and fifth.qqq == pytest.approx(22.5)


def test_after_close_uses_the_next_session_and_ignores_earlier_price_changes():
    first, fifth = _moves("After close")
    assert first.start == DAYS[1] and first.end == DAYS[2] and first.change == pytest.approx(-100 * 5/110)
    assert fifth.end == DAYS[6] and fifth.change == pytest.approx(100 * 5/110)
    first, fifth = _moves("After close", DAYS[5])
    assert first.end == DAYS[6] and first.opening == 120 and first.closing == 115
    assert fifth.change is None and "Waiting" in fifth.reason
    assert _moves("After close", DAYS[-1])[0].change is None


def test_never_shorten_the_five_session_window_or_shift_a_missing_close():
    damaged = _quote()
    damaged["closes"].pop(2)
    first, fifth = _moves(status=damaged)
    assert first.change == pytest.approx(10) and fifth.change is None and "Missing" in fifth.reason
    assert _moves("After close", status=damaged)[0].change is None
    other = {**FUNDS, "SPY": FUNDS["SPY"][:3] + FUNDS["SPY"][4:]}
    first, fifth = _moves(funds=other)
    assert first.spy == pytest.approx(9) and fifth.spy is None and fifth.qqq == pytest.approx(22.5)


@pytest.mark.parametrize("fault", ["split", "unknown", "pending", "stale", "ticker", "future", "missing",
                                    "timing", "weekend", "holiday", "source", "not yet closed"])
def test_ineligible_events_cannot_show_a_move(fault):
    status = _quote()
    timing, day, now = "Before open", DAYS[1], _NOW
    if fault == "split":
        status["last_split"] = DAYS[1]
    elif fault == "unknown":
        del status["last_split"]
    elif fault == "pending":
        status["split_review_date"] = DAYS[-1]
    elif fault == "stale":
        status["price_status"] = "stale"
    elif fault == "ticker":
        status["price_url"] = status["price_url"].replace("FICT", "OTHER")
    elif fault == "future":
        day = "2026-12-16"
    elif fault == "missing":
        status["closes"].pop(1)
    elif fault == "timing":
        timing = "Time not specified"
    elif fault == "weekend":
        day = "2026-12-05"
    elif fault == "holiday":
        day = "2026-11-26"
    elif fault == "source":
        status["price_success_at"] = "2026-12-15T11:00:00Z"
    elif fault == "not yet closed":
        day, now = DAYS[-1], _NOW.replace(hour=19)
    assert all(m.reason and m.change is m.spy is m.qqq is None
               for m in _moves(timing, day, status=status, now=now))


def test_exchange_holiday_early_close_and_special_closure_are_not_calendar_guesses():
    closes = [("2026-11-25", 50), ("2026-11-27", 51), ("2026-11-30", 40)]
    early = datetime(2026, 11, 27, 18, 5, tzinfo=timezone.utc)
    first, _ = _moves("After close", closes[0][0], status=_quote(closes[:2]), now=early, funds={})
    assert first.end == "2026-11-27" and first.change == pytest.approx(2) and first.spy is None
    assert _moves("Before open", closes[1][0], status=_quote(closes[:2]), now=early.replace(hour=17))[0].reason
    closes = [("2025-01-08", 100), ("2025-01-10", 107)]
    first, _ = _moves("Before open", closes[1][0], status=_quote(closes), funds={},
                      now=datetime(2025, 1, 10, 22, tzinfo=timezone.utc))
    assert first.change == pytest.approx(7)


def test_calendar_shows_both_windows_and_owner_review_does_not_replace_an_announcement(
        tmp_path, sheet, monkeypatch, portfolio):
    from src import holdings_review_ui

    portfolio[1][KEY].update(_quote())
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (FUNDS, ()))
    with monkeypatch.context() as clock:
        recorded = _NOW.replace(day=2)
        clock.setattr(events, "_now", lambda: recorded)
        entry = events.Announcement(*KEY, "2026-09-30", DAYS[1], "Before open", "2026-12-01", LINK, recorded.isoformat())
        events._save(tmp_path, sheet.revision, None, KEY, entry)
    original = events.announcements(tmp_path)
    app = _open(tmp_path)
    html = _html(app)
    assert "Scheduled date" in html and "+10.00%" in html and "+20.00%" in html
    assert "+9.00 pp" in html and "+22.50 pp" in html
    assert "1 session" in html and "5 sessions" in html and LINK in html
    app.checkbox(key="hp-release-review").check().run()
    assert not app.exception
    next(d for d in app.date_input if d.label == "Actual release date (ET)").set_value(date.fromisoformat(DAYS[1])).run()
    next(s for s in app.selectbox if s.label == "Actual release timing (ET)").select("After close").run()
    assert not app.exception and "Owner-entered release" in _html(app) and "−4.55%" in _html(app)
    assert "Scheduled date" not in _html(app)
    next(d for d in app.date_input if d.label == "Actual release date (ET)").set_value(date.fromisoformat(DAYS[3])).run()
    assert not app.exception and "Owner-entered release" not in _html(app) and "Scheduled date" not in _html(app)
    assert next(s for s in app.selectbox if s.label == "Actual release timing (ET)").value == events.SESSIONS[0]
    app.selectbox(key="hp-release-company").select(("MOCK", "0000005678")).run()
    assert not app.exception and "Owner-entered release" not in _html(app)
    assert "Scheduled date" in _html(app) and events.announcements(tmp_path) == original
    assert "Owner-entered release" not in _html(_open(tmp_path))


def test_a_rescheduled_release_never_uses_the_original_session_or_changes_the_saved_date(
        tmp_path, sheet, portfolio, monkeypatch):
    from src import holding_disclosures
    from test_holding_disclosures import _packet

    portfolio[1][KEY].update(_quote())
    with monkeypatch.context() as clock:
        recorded = _NOW.replace(day=2)
        clock.setattr(events, "_now", lambda: recorded)
        entry = events.Announcement(*KEY, "2026-09-30", DAYS[1], "Before open", "2026-12-01", LINK, recorded.isoformat())
        events._save(tmp_path, sheet.revision, None, KEY, entry)
    before = events.announcements(tmp_path)
    packet = dict(_packet(), published=DAYS[2], prior_end="2025-09-30", quote=None,
                  quarters=[dict(end=entry.period, eps=1, source=LINK)])
    monkeypatch.setattr(holding_disclosures, "read_private_preferences", lambda *a: {KEY[1]: packet})
    app = _open(tmp_path)
    assert any("disclosure lists 2026-12-08" in c.value for c in app.caption)
    assert "Scheduled date" not in _html(app)
    app.checkbox(key="hp-release-review").check().run()
    assert not app.exception and any(link.proto.url == LINK for link in app.get("link_button"))
    assert events.announcements(tmp_path) == before
