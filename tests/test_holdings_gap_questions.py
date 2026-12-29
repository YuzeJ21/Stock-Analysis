"""A price pattern can prompt a question, never a saved business link."""
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

from src import holdings_hypothesis_store as store, holdings_review_ui
from src.holdings_adjusted_moves import adjusted_windows
from src.holdings_drivers import _displayed_evidence
from src.holdings_gap_questions import find_pairs
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_sessions import close_time
from test_holdings_adjusted_moves import _sample
from test_holdings_beta import A, B, OLD, HISTORY, FUNDS
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_linked_shortfalls import _idea
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio

_QUESTION = "Infrastructure spending across holdings"


def test_joint_days_and_link_timing_use_exact_pairs_and_distinct_fund_windows():
    profile = SimpleNamespace(positions=(A, B, OLD), confirmed=True, unmatched=False)
    windows, _ = adjusted_windows(*_sample(), now=_NOW)
    notes = {p.identity: _summary("Capital spending increased.") for p in profile.positions}
    evidence = _displayed_evidence(_QUESTION, notes, notes)
    close = close_time(date.fromisoformat(HISTORY[63]))
    indirect = (_idea((A, OLD), close-timedelta(days=3), evidence), _idea((B, OLD), close-timedelta(days=2), evidence))
    def find(history, fits=windows):
        return find_pairs(profile, fits, "SPY", notes, history, _NOW)["AAA / BBB"]
    missed = find(indirect)
    assert missed.status == "No saved link" and not missed.current
    assert missed.days == missed.common == (0, 1) and (missed.worst, missed.next_worst) == (1, 0)
    assert find((), {"SPY": windows["SPY"]}).common is None
    assert find((), dict(windows, QQQ=replace(windows["QQQ"], dates=HISTORY[1:]))).common is None
    direct = (*indirect, _idea((A, B, OLD), close, evidence))
    assert find(direct).status == "Current" and find(direct).after == (1,)
    notes[OLD.identity] = _summary("Capital spending decreased.")
    assert find(direct).status == "Recheck evidence" and not find(direct).after
    notes.pop(A.identity)
    assert not find(direct).questions


def _app(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    saved = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, saved.positions, project_root=tmp_path, as_of=HISTORY[60])
    _, bars, funds = _sample()
    paths = (bars[A.identity]["closes"], bars[B.identity]["closes"], FUNDS["SPY"], FUNDS["SPY"])
    for p, prices in zip(profile.positions, paths, strict=True):
        checks[p.identity].update(last_split=None, closes=prices.copy(), close=prices[-1][1])
    notes = {profile.positions[0].identity: _summary("Capital spending increased."),
             profile.positions[1].identity: _summary("Data center sales decreased.")}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    app = _open(tmp_path)
    _section(app, "Stress test")
    app.checkbox(key="hp-adjusted").check().run()
    app.checkbox(key="hp-gap-discover").check().run()
    rows = _table(app, "Recurring shortfalls and research gaps")
    assert [r[1:6] for r in rows] == [["No saved link", "2", "2", "—", HISTORY[65]]]
    assert rows[0][7] == HISTORY[64]
    _widget(app.selectbox, "Investigate a recurring pair").select(rows[0][0]).run()
    assert [r[0] for r in _table(app, f"Joint gaps for {rows[0][0]} vs SPY")] == [HISTORY[65], HISTORY[64]]
    _widget(app.selectbox, "Check a possible business question").select(_QUESTION).run()
    assert not app.exception
    return app, profile, notes


def test_opening_a_question_leaves_links_roles_and_consent_with_owner(tmp_path, portfolio, monkeypatch):
    app, profile, _ = _app(tmp_path, portfolio, monkeypatch)
    _widget(app.button, "Review this question in Financials").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Financials"
    assert app.selectbox(key="hp-driver-question").value == _QUESTION
    assert app.checkbox(key="hp-driver-shared").value
    boxes = [w for w in app.checkbox if "in this hypothesis" in w.label]
    assert len(boxes) == 2 and not any(w.value for w in boxes)
    assert store.load_hypotheses(tmp_path) == ((), None)
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == profile


def test_changes_between_views_cancel_the_question(tmp_path, portfolio, monkeypatch):
    app, profile, notes = _app(tmp_path, portfolio, monkeypatch)
    notes[profile.positions[0].identity] = _summary("Capital spending decreased.")
    _widget(app.button, "Review this question in Financials").click().run()
    assert not app.exception and any("Reopen this pair" in w.value for w in app.warning)
    assert not any(w.label == "Compare business drivers" for w in app.selectbox)
    assert store.load_hypotheses(tmp_path) == ((), None)


def test_a_changed_fitting_window_cannot_open_an_old_pair(tmp_path, portfolio, monkeypatch):
    app, profile, _ = _app(tmp_path, portfolio, monkeypatch)
    portfolio[1][profile.positions[2].identity]["closes"][7] = (HISTORY[7], 99.)
    _widget(app.button, "Review this question in Financials").click().run()
    assert not app.exception and any("Reopen this pair" in w.value for w in app.warning)
    assert not any(w.label == "Compare business drivers" for w in app.selectbox)
