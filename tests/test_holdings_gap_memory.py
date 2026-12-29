"""Private paired observations can be reopened but never silently replaced."""
from datetime import date, timedelta

import pytest

from src import holdings_benchmarks as funds, holdings_hypothesis_store as store, holdings_hypothesis_ui
from src import holdings_gap_memory as memory
from src.holdings_analytics import analyze_holdings
from src.holdings_drivers import _displayed_evidence
from src.holdings_gap_followup import review
from src.holdings_profile import load_position_profile
from src.holdings_sessions import close_time
from test_holdings_beta import HISTORY, FUNDS
from test_holdings_business_review import _widget
from test_holdings_daily_session import _button
from test_holdings_gap_followup import _series
from test_holdings_linked_shortfalls import _idea
from test_holdings_profile import _path
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup, _open_shortlist
from test_holdings_drivers import _summary


def _fund(root, ticker, prices):
    raw = "ticker,date,close\n"+"".join(f"{ticker},{d},{p}\n" for d, p in prices)
    funds.import_benchmark_csv(ticker, raw.encode(), source_url=funds._history_url(ticker),
                               profile_key="local", project_root=root, today=_NOW.date())


def _prepare(tmp_path, portfolio, monkeypatch):
    profile, original, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    _, checks = portfolio
    for p in profile.positions:
        prices = _series() if p in profile.positions[:2] else FUNDS["SPY"].copy()
        checks[p.identity].update(closes=prices, close=prices[-1][1], last_split=None)
    first, second = [p.identity for p in profile.positions[:2]]
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center demand grew.")}
    idea = _idea(profile.positions[:2], close_time(date.fromisoformat(HISTORY[73])),
                 _displayed_evidence(original[0][0].question, notes, notes))
    monkeypatch.setattr(store, "_now", lambda: _NOW.fromisoformat(idea.saved_at))
    store.save_hypothesis(tmp_path, idea.question, idea.event, idea.links, profile_revision=profile.revision,
                          revision=original[1])
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    for name in ("SPY", "QQQ"):
        _fund(tmp_path, name, FUNDS["SPY"])
    # The portfolio fixture supplies checked synthetic Monitor rows. Keep the real local fund and note readers.
    monkeypatch.setattr(memory, "monitor_cache_revision", lambda fd, key: (1,))
    monkeypatch.setattr(holdings_hypothesis_ui, "_monitor_revision", lambda st: (1,))
    monkeypatch.setattr(memory, "_read_cache", lambda *args: [])
    prices = funds.load_benchmarks(profile_key="local", project_root=tmp_path, today=_NOW.date())
    result = analyze_holdings(profile.positions, checks, today=_NOW.date(), benchmarks=prices, positions_as_of=profile.as_of)
    sample, issue = review(idea, result, checks, prices, _NOW)
    assert not issue
    names = tuple(k[0] for k in (first, second))
    return profile, idea, names, memory.fingerprint(idea, sample, names)


def test_same_window_needs_fresh_holdings_prices_monitor_and_owner_version(tmp_path, portfolio, monkeypatch):
    profile, idea, names, facts = _prepare(tmp_path, portfolio, monkeypatch)
    def keep(revision=None, cache=(1,), sheet=profile.revision):
        memory.save(tmp_path, sheet, revision, cache, idea, names, facts, "Inspect order mix.")
    for args in (dict(cache=None), dict(cache=(2,)), dict(sheet="different")):
        with pytest.raises(ValueError):
            keep(**args)
    changed = FUNDS["SPY"].copy()
    changed[77] = HISTORY[77], 93.
    _fund(tmp_path, "QQQ", changed)
    with pytest.raises(ValueError):
        keep()
    assert memory.history(tmp_path) == ((), None)
    _fund(tmp_path, "QQQ", FUNDS["SPY"])
    keep()
    rows, version = memory.history(tmp_path)
    assert len(rows) == 1 and (rows[0].before, rows[0].after) == (2, 0)
    monkeypatch.setattr(memory, "_now", lambda: _NOW+timedelta(minutes=1))
    with pytest.raises(ValueError):
        keep()
    with pytest.raises(ValueError):
        keep(version)
    path = _path(tmp_path).with_name(memory._FILE)
    assert path.stat().st_mode & 0o777 == 0o600
    assert all(s not in path.read_text() for s in ("shares", "closes", "prices", "moves", idea.event))
    path.write_bytes(path.read_bytes().replace(b"Inspect", b"Replace"))
    with pytest.raises(ValueError):
        memory.history(tmp_path)


def test_owner_can_revisit_the_exact_link_without_available_prices(tmp_path, portfolio, monkeypatch):
    profile, idea, _, _ = _prepare(tmp_path, portfolio, monkeypatch)
    app = _open(tmp_path)
    _button(app, f"Five sessions after my link · FICT / MOCK · {idea.saved_at}").click().run()
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    _widget(app.checkbox, "Keep my interpretation of this pair").check().run()
    note = "Check whether order growth moved into next quarter."
    _widget(app.text_input, "What would I check about this pattern next?").input(note).run()
    assert memory.history(tmp_path) == ((), None)
    _button(app, "Save my five-session interpretation").click().run()
    assert not app.exception and any("Checked against retained evidence" in t.value for t in app.text)
    assert memory.history(tmp_path)[0][0].interpretation == note
    for status in portfolio[1].values():
        status["price_status"] = "stale"
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    app.selectbox(key="hp-driver-question").select(idea.question)
    _open_shortlist(app)
    app.checkbox(key="hp-driver-shared").check()
    _open_shortlist(app)
    _widget(app.checkbox, "Recall my five-session interpretations").check()
    _open_shortlist(app)
    assert any("Historical interpretation" in t.value and note in t.value for t in app.text)
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == profile
