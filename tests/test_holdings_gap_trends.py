"""Joint miss attribution at the opening and closing position sheets."""
from dataclasses import replace

import pytest

from src import holdings_review_ui
from src.holdings_adjusted_moves import Move, adjusted_windows
from src.holdings_gap_trends import Day, Period, explain, periods
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_adjusted_moves import _sample
from test_holdings_beta import HISTORY, FUNDS
from test_holdings_business_review import _table
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio


def test_frequency_weight_and_depth_reconcile_and_do_not_explain_a_missing_baseline():
    a = Period((Day(1, ("A", "B"), .5, -1),))
    b = Period((Day(11, ("A", "B"), .25, -1), Day(12, ("B", "C"), .25, -1)))
    effects = explain(a, b)
    assert effects[0] < 0 < effects[1] and effects[2] < 0
    assert sum(effects) == pytest.approx(b.contribution - a.contribution)
    assert explain(b, a) == pytest.approx(tuple(-e for e in effects))
    assert explain(a, Period(())) is None
    assert explain(a, Period(a.days*2)) == pytest.approx((-.1, 0, 0))


def test_three_shared_misses_in_a_session_do_not_triple_count_stocks_and_skip_oldest_return():
    w = adjusted_windows(*_sample(), now=_NOW)[0]["SPY"]
    fit = replace(w.stocks["AAA"], moves=tuple(Move(-1 if i in (0, 10, 11, 20) else 0, 0) for i in range(21)))
    w = replace(w, stocks=dict.fromkeys(w.stocks, fit))
    earlier, recent = periods(w)
    assert [d.index for d in earlier.days] == [10]
    assert [d.index for d in recent.days] == [11, 20]
    assert recent.factors == pytest.approx((.2, 1, -1))
    assert periods(w, ("AAA", "MISSING")) is None
    assert periods(w, ("AAA", "BBB"))[1].contribution > recent.contribution


def test_switching_companies_separates_window_and_mix_and_withholds_an_incomplete_opening_fit(
        tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    saved = load_position_profile("local", tracked, project_root=tmp_path)
    first, same, added, other = saved.positions
    save_positions("local", tracked, (first, same, other), as_of=HISTORY[63], project_root=tmp_path)
    latest = save_positions("local", tracked, (same, added, other), as_of=HISTORY[-1], project_root=tmp_path)
    for p, misses in ((first, (65, 76)), (same, (65, 76, 80)), (added, (76, 80)), (other, ())):
        path = FUNDS["SPY"].copy()
        for i in misses:
            path[i] = HISTORY[i], path[i][1]-3
        checks[p.identity].update(last_split=None, closes=path, close=path[-1][1])
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (FUNDS, ()))
    app = _open(tmp_path)
    _section(app, "Stress test")
    app.checkbox(key="hp-adjusted").check().run()
    app.checkbox(key="hp-gap-trends").check().run()
    title = "Joint shortfall trends vs SPY"
    assert _table(app, title)[0][1:3] == ["0", "2"]
    assert _table(app, title)[0][5:8] == ["—"]*3
    compare = "What changed with the position sheet?"
    rows = _table(app, compare)
    assert [r[1] for r in rows] == ["In both", "Former pair", "Added pair"]
    assert rows[1][4].startswith("+") and rows[2][4].startswith("−")
    assert len(_table(app, "Joint shortfall dates at latest quantities")) == 2
    checks[first.identity]["closes"].pop(2)
    app.run()
    assert not _table(app, compare) and _table(app, title)
    assert any("including former names" in c.value for c in app.caption)
    assert load_position_profile("local", tracked, project_root=tmp_path) == latest
