"""A new price association can open a business question, never create a link."""
from dataclasses import replace
from types import SimpleNamespace

from src import holdings_review_ui, holdings_hypothesis_store as store
from src.holdings_adjusted_moves import adjusted_windows
from src.holdings_daily_gaps import cue
from src.holdings_gap_questions import find_pairs
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_adjusted_moves import _sample
from test_holdings_beta import A, B, OLD, HISTORY, FUNDS
from test_holdings_business_review import _widget
from test_holdings_daily_session import _button, _questions, _select
from test_holdings_drivers import _summary
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio


def test_only_new_two_fund_recurrences_with_topics_and_without_current_links_reach_daily():
    profile = SimpleNamespace(positions=(A, B, OLD), confirmed=True, unmatched=False, revision="sheet")
    windows, _ = adjusted_windows(*_sample(), now=_NOW)
    notes = {A.identity: _summary("Capital spending grew."), B.identity: _summary("Data center orders fell.")}
    pair = find_pairs(profile, windows, "SPY", notes, (), _NOW)["AAA / BBB"]
    def make(funds=windows, **changes):
        return cue(profile, funds, notes, "AAA / BBB", replace(pair, **changes))
    assert not make(common=(0, 1, 10, 11, 20))
    assert not make(common=(0, 1, 10, 11))
    assert not make(common=(11, 12), questions=())
    assert not make(common=(11, 12), current=("reviewed",))
    assert not make({"SPY": windows["SPY"]}, common=(11, 12))
    valid = make(common=(0, 10, 11, 20))
    assert valid.earlier == (HISTORY[74],) and valid.recent == (HISTORY[75], HISTORY[84])
    assert valid.reading().holdings == ("AAA", "BBB")
    notes[OLD.identity] = _summary("Cloud sales eased.")
    assert valid == make(common=(0, 10, 11, 20))
    notes[A.identity] = _summary("Capital spending fell.")
    assert valid.reading().version != make(common=(0, 10, 11, 20)).reading().version


def test_daily_session_opens_specific_pair_retains_place_and_rejects_changed_notes(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    initial = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, initial.positions, project_root=tmp_path, as_of=HISTORY[61])
    for p in profile.positions:
        path = FUNDS["SPY"].copy()
        if p in profile.positions[:2]:
            for i in (79, 82):
                path[i] = HISTORY[i], path[i][1]-12
        checks[p.identity].update(closes=path, close=path[-1][1], last_split=None)
    notes = {profile.positions[0].identity: _summary("Capital spending increased."),
             profile.positions[1].identity: _summary("Data center revenue fell.")}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (FUNDS, ()))
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    label = "Investigate a new recurring pair · FICT / MOCK"
    app = _open(tmp_path)
    assert _button(app, label)
    app.button(key="hp-reading-start").click().run()
    topic = _select(app, label)
    _button(app, "Inspect both funds and the business question").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Stress test"
    assert _widget(app.selectbox, "Investigate a recurring pair").value == "FICT / MOCK"
    assert _widget(app.selectbox, "Check a possible business question").value == "Infrastructure spending across holdings"
    app.button(key="hp-reading-back").click().run()
    assert _questions(app).value == topic
    app = _open(tmp_path)
    stale = _button(app, label)
    notes[profile.positions[0].identity] = _summary("Capital spending declined.")
    stale.click().run()
    assert not app.exception and any("available questions changed" in w.value for w in app.warning)
    assert not _widget(app.selectbox, "Investigate a recurring pair").value
    assert store.load_hypotheses(tmp_path) == ((), None)
