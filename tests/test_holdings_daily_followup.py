"""Follow a reviewed pair when recurrence stops without restoring old approval."""
from dataclasses import replace
from datetime import date

from src import holdings_review_ui, holdings_hypothesis_store as store
from src.holdings_daily_followup import completed
from src.holdings_sessions import close_time
from test_holdings_beta import HISTORY, FUNDS
from test_holdings_business_review import _table, _widget
from test_holdings_daily_session import _button, _questions, _select
from test_holdings_gap_followup import _data, _series
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_no_early_or_single_benchmark_result_and_no_repetition_on_unrelated_changes():
    from types import SimpleNamespace
    from src.holdings_analytics import analyze_holdings
    from test_holdings_beta import A, B

    row, result, checks = _data()
    profile = SimpleNamespace(revision="initial")
    def find(r=result, funds=FUNDS):
        return list(completed(profile, [row], r, checks, funds, _NOW))
    assert not find(funds={"SPY": FUNDS["SPY"]})
    (one, _), = find()
    assert one.end == HISTORY[79]
    checks[A.identity]["closes"][81] = HISTORY[81], 110.
    changed = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=FUNDS, positions_as_of=HISTORY[62])
    assert find(changed)[0][0] == one
    checks[A.identity]["closes"][71] = FUNDS["SPY"][71]
    changed = analyze_holdings((A, B), checks, today=_NOW.date(), benchmarks=FUNDS, positions_as_of=HISTORY[62])
    assert not find(changed)


def test_reading_opens_the_exact_link_requires_fresh_consent_and_drops_a_corrected_window(
        tmp_path, portfolio, monkeypatch):
    profile, original, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    stamp = close_time(date.fromisoformat(HISTORY[73])).astimezone(_NOW.tzinfo)
    group = replace(original[0][0], saved_at=stamp.isoformat())
    monkeypatch.setattr(store, "load_hypotheses", lambda root: ((group,), (1,)))
    funds = {"SPY": FUNDS["SPY"], "QQQ": FUNDS["SPY"]}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    for p in profile.positions:
        prices = _series() if p in profile.positions[:2] else FUNDS["SPY"].copy()
        portfolio[1][p.identity].update(closes=prices, close=prices[-1][1], last_split=None)
    app = _open(tmp_path)
    title = "Five sessions after my link · FICT / MOCK · "+stamp.isoformat()
    assert _button(app, title)
    app.button(key="hp-reading-start").click().run()
    topic = _select(app, title)
    _button(app, "Review the fixed comparison").click().run()
    table = "Did the same pairs keep falling short?"
    assert not _table(app, table) and any(group.event in t.value for t in app.text)
    assert not any(w.label == "Focus on a shared business assumption" for w in app.multiselect)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    assert _table(app, table)[0][1:] == ["2", "0", "No longer recurring", "2", "0", "No longer recurring"]
    app.button(key="hp-reading-back").click().run()
    assert _questions(app).value == topic
    app = _open(tmp_path)
    old = _button(app, title)
    for p in profile.positions[:2]:
        portfolio[1][p.identity]["closes"][71] = FUNDS["SPY"][71]
    old.click().run()
    assert not _table(app, table)
    assert any("five-session evidence changed" in w.value for w in app.warning)


def test_daily_opens_the_triggering_pair_inside_a_larger_reviewed_group(tmp_path, portfolio, monkeypatch):
    from src.holdings_drivers import _displayed_evidence
    from test_holdings_drivers import _summary
    from test_holdings_linked_shortfalls import _idea

    profile, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    notes = {p.identity: _summary("Capital spending fell.") for p in profile.positions[:3]}
    stamp = close_time(date.fromisoformat(HISTORY[73]))
    evidence = _displayed_evidence("Infrastructure spending across holdings", notes, notes)
    group = _idea(profile.positions[:3], stamp, evidence)
    monkeypatch.setattr(store, "load_hypotheses", lambda root: ((group,), (1,)))
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    funds = {"SPY": FUNDS["SPY"], "QQQ": FUNDS["SPY"]}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    for p in profile.positions:
        path = _series() if p in profile.positions[1:3] else FUNDS["SPY"].copy()
        portfolio[1][p.identity].update(closes=path, close=path[-1][1], last_split=None)
    app = _open(tmp_path)
    title = "Five sessions after my link · MOCK / SAMP · "+group.saved_at
    assert [b.label for b in app.button if b.label.startswith("Five sessions after my link")] == [title]
    _button(app, title).click().run()
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    assert len(_table(app, "Fixed comparison for MOCK / SAMP vs SPY")) == 10
    assert not _table(app, "Fixed comparison for FICT / MOCK vs SPY")
