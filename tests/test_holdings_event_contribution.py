"""Confirmed opening shares only, on the exact dates used by the event comparison."""
from dataclasses import replace
from datetime import date

import pytest

from src import holdings_event_moves as moves
from src.holdings_profile import Position, PositionSnapshot, save_positions
from test_holdings_analytics import _check
from test_holdings_event_moves import DAYS, STOCK, _moves, _quote
from test_holdings_events import KEY, _open
from test_holdings_review_ui import _NOW, _html


pytest_plugins = ("test_holdings_events",)
PEER = Position("MOCK", "0000005678", 10)
BASE = PositionSnapshot((STOCK, PEER), DAYS[0], True)


def _checks():
    other = dict(_check(PEER, list(zip(DAYS, (50, 46, 47, 48, 53, 45, 44, 48), strict=True))), last_split=None)
    return {KEY: _quote(), PEER.identity: other}


def _impact(*sheets, index=0, checks=None):
    return moves.event_contribution(sheets, KEY, _moves()[index], _checks() if checks is None else checks, now=_NOW)


def test_price_contributions_use_opening_value_and_ignore_holdings_recorded_after_the_window():
    newer = replace(BASE, as_of=DAYS[6], positions=(replace(STOCK, shares=100),))
    first, issue = _impact(BASE, newer)
    assert not issue and first.sheet == DAYS[0]
    assert first.issuer_usd == 50 and first.others_usd == -40
    assert first.issuer_pp == pytest.approx(5) and first.change == pytest.approx(1)
    fifth, issue = _impact(BASE, newer, index=1)
    assert not issue and fifth.issuer_usd == 100 and fifth.others_usd == -50
    assert fifth.issuer_pp == pytest.approx(10) and fifth.change == pytest.approx(5)


@pytest.mark.parametrize("problem", ["no opening", "estimate", "other issuer", "provisional", "quantity",
                                     "closed", "round trip", "added", "end date"])
def test_never_backfill_shares_or_ignore_a_change_inside_the_window(problem):
    history = [BASE]
    if problem == "no opening":
        history = [replace(BASE, as_of=DAYS[1])]
    elif problem == "estimate":
        history = [replace(BASE, confirmed=False)]
    elif problem == "other issuer":
        history = [replace(BASE, positions=(replace(STOCK, sec_cik="0000001235"), PEER))]
    elif problem == "provisional":
        history.append(replace(BASE, as_of=DAYS[2], confirmed=False))
    elif problem == "added":
        history = [replace(BASE, positions=(STOCK,)), replace(BASE, as_of=DAYS[1])]
    else:
        positions = (STOCK,) if problem == "closed" else (STOCK, replace(PEER, shares=7))
        history.append(PositionSnapshot(positions, DAYS[5] if problem == "end date" else DAYS[2], True))
        if problem == "round trip":
            history.append(replace(BASE, as_of=DAYS[3]))
    result, issue = _impact(*history, index=1)
    assert result is None and issue


def test_final_corrections_and_basis_changes_preserve_fixed_quantity_comparisons():
    changed = replace(BASE, as_of=DAYS[3], positions=(STOCK,))
    corrected = replace(BASE, as_of=DAYS[3], positions=(replace(STOCK, cost_basis=80), PEER))
    assert _impact(BASE, changed, index=0)[0].change == 1
    assert _impact(replace(BASE, confirmed=False), BASE, changed, corrected, index=1)[0].change == 5


@pytest.mark.parametrize("problem", ["gap", "split", "unknown", "stale", "observed early", "missing", "mismatch"])
def test_an_unmatched_stock_holds_only_the_affected_portfolio_intervals(problem):
    checks = _checks()
    peer = checks[PEER.identity]
    if problem == "gap":
        peer["closes"].pop(3)
        assert _impact(BASE, checks=checks)[0].change == 1
    elif problem == "split":
        peer["last_split"] = DAYS[1]
    elif problem == "unknown":
        del peer["last_split"]
    elif problem == "stale":
        peer["price_status"] = "stale"
    elif problem == "observed early":
        peer["price_success_at"] = "2026-12-15T15:00:00Z"
    elif problem == "missing":
        checks.pop(PEER.identity)
    elif problem == "mismatch":
        checks[KEY]["closes"][0] = (DAYS[0], 101)
    impact, reason = _impact(BASE, index=1, checks=checks)
    assert impact is None and reason


def test_four_stock_event_attribution_retains_the_stock_result_on_a_peer_gap(tmp_path, sheet, portfolio):
    tracked, checks = portfolio
    save_positions("local", tracked, sheet.positions, project_root=tmp_path, as_of=DAYS[0], confirmed=True)
    for key, status in checks.items():
        if key == KEY:
            status.update(_quote())
        else:
            status.update(closes=[(d, 100) for d in DAYS], close=100)
    app = _open(tmp_path)
    app.checkbox(key="hp-release-review").check().run()
    next(d for d in app.date_input if d.label == "Actual release date (ET)").set_value(date.fromisoformat(DAYS[1])).run()
    next(s for s in app.selectbox if s.label == "Actual release timing (ET)").select("Before open").run()
    app.checkbox(key="hp-event-contribution").check().run()
    assert not app.exception
    html = _html(app).split('aria-label="Portfolio moves over the same dates"')[-1]
    assert "+$10.00" in html and "+1.00 pp" in html and "+2.00 pp" in html and DAYS[0] in html
    checks[PEER.identity]["closes"].pop(3)
    app.run()
    assert not app.exception
    html = _html(app)
    assert "Price moves around earnings" in html and "+20.00%" in html
    body = html.split('aria-label="Portfolio moves over the same dates"')[-1]
    assert "+1.00 pp" in body and "+2.00 pp" not in body
    assert any("MOCK" in c.value and "5 sessions" in c.value for c in app.caption)
