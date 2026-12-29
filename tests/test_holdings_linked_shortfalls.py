"""Dated link review, deduplicated groups and the largest contributing shortfall."""
from datetime import date, timedelta, timezone

import pytest

from src import holdings_hypothesis_store as store, holdings_review_ui
from src.holdings_adjusted_moves import adjusted_windows
from src.holdings_analytics import analyze_holdings
from src.holdings_drivers import _displayed_evidence
from src.holdings_linked_shortfalls import trace
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_sessions import close_time
from test_holdings_adjusted_moves import _sample
from test_holdings_analytics import _check
from test_holdings_beta import A, B, OLD, HISTORY, FUNDS
from test_holdings_drivers import _summary
from test_holdings_review_ui import _NOW, _html, _open, _section
from test_holdings_risk_mix import _weight_rows

pytest_plugins = ("test_holdings_review_ui",)


def _idea(positions, saved, evidence=None):
    links = tuple(store.HypothesisLink(*p.identity, "Order volume.", "Watch margin.",
                                      evidence[p.identity] if evidence else "a"*64)
                  for p in positions)
    return store.Hypothesis("Infrastructure spending across holdings", "Demand falls.", links,
                            saved.astimezone(timezone.utc).isoformat())


def _window(extra):
    _, bars, funds = _sample()
    path = FUNDS["SPY"].copy()
    path[64] = HISTORY[64], 104 + extra
    bars[OLD.identity] = dict(_check(OLD, path), last_split=None)
    result = analyze_holdings((A, B, OLD), bars, today=_NOW.date(), benchmarks=funds, positions_as_of=HISTORY[-1])
    return adjusted_windows(result, bars, funds, now=_NOW)[0]["SPY"]


def test_broad_miss_and_offset_disappear_when_other_stocks_cover_the_remainder():
    saved = close_time(date.fromisoformat(HISTORY[62]))
    group = _idea((A, B), saved)
    one = trace(_window(0), (group,))[0]
    assert one.timing == "After" and one.both and one.persists and one.breadth == 2
    assert one.rest == pytest.approx(one.linked/2)
    second = trace(_window(.25), (group,))[0]
    assert second.linked < 0 and second.rest < 0 and second.other > 0 and second.both and not second.persists
    assert second.portfolio == pytest.approx(second.linked + second.other)


def test_later_save_sets_combined_cutoff_and_overlapping_holding_counts_once():
    window = _window(.25)
    first = _idea((A, B), close_time(date.fromisoformat(HISTORY[62])))
    second = _idea((B, OLD), close_time(date.fromisoformat(HISTORY[64])) + timedelta(hours=1))
    days = trace(window, (first, second))
    assert [d.timing for d in days[:3]] == ["Before", "Spans save", "After"]
    assert days[0].breadth == 2 and days[0].other == 0
    for day in days:
        assert day.linked == pytest.approx(day.portfolio, abs=1e-10)
    assert trace(window, (first,))[1].timing == "After"


def test_stress_link_requires_current_consent_and_expires_on_new_prices_or_disclosures(
        tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=HISTORY[60], confirmed=True)
    _, bars, funds = _sample()
    for p, series in zip(profile.positions, (bars[A.identity]["closes"], bars[B.identity]["closes"],
                                             FUNDS["SPY"], FUNDS["SPY"]), strict=True):
        checks[p.identity].update(last_split=None, closes=series.copy(), close=series[-1][1])
    notes = {k: _summary("Capital spending increased.") for k in checks}
    evidence = _displayed_evidence("Infrastructure spending across holdings", notes.keys(), notes)
    group = _idea(profile.positions[:2], close_time(date.fromisoformat(HISTORY[60])), evidence)
    reads = []
    monkeypatch.setattr(store, "load_hypotheses", lambda root: (reads.append(True) or (group,), (1,)))
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    app = _open(tmp_path)
    _section(app, "Stress test")
    reads.clear()
    app.checkbox(key="hp-adjusted").check().run()
    assert not app.exception and not reads
    app.checkbox(key="hp-gap-links").check().run()
    assert not app.exception
    selector = next(w for w in app.multiselect if w.label == "Focus on a shared business assumption")
    selector.set_value([group.saved_at]).run()
    title = "Business links and shortfalls vs SPY"
    assert title not in _html(app)
    def consent():
        next(w for w in app.checkbox if w.label == "I reviewed the business links and current disclosures").check().run()
        assert not app.exception
    consent()
    rows = _weight_rows(_html(app), title)
    assert rows[0][1:6] == ["After", "21", "2", "2", "2"]
    assert f"Contributions to linked gaps on {HISTORY[65]}" in _html(app)
    checks[profile.positions[-1].identity]["closes"][7] = HISTORY[7], 99.
    app.run()
    assert not app.exception and title not in _html(app)
    consent()
    assert title in _html(app)
    notes[profile.positions[0].identity] = _summary("Capital spending declined.")
    app.run()
    assert not app.exception and title not in _html(app) and "Joint shortfalls vs SPY" in _html(app)
    assert profile == load_position_profile("local", tracked, project_root=tmp_path)
