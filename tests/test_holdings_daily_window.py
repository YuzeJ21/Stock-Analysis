"""A Daily shortcut to the verified reporting window expires as the next filing arrives."""
from dataclasses import replace
from datetime import timedelta

import test_holdings_reporting_window as season
from src import holdings_daily_window as daily, holdings_intelligence, holdings_review_ui
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_daily import _daily
from test_holdings_daily_session import _select
from test_holdings_reporting_window import _during_season, window
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio


def test_daily_cue_has_no_private_fields_and_refresh_is_not_a_new_outcome(monkeypatch):
    profile, context, history, entries, capture = _during_season(monkeypatch)
    a, b = (p.identity for p in profile.positions[:2])
    cue, = daily.discover(profile, entries, history, context, {})
    question = cue.reading()
    assert question.holdings == ("FICT", "MOCK")
    assert all(t not in repr(question) for t in ("$114.00", "Test demand.", "sec.gov", "108.80"))
    assert not daily.discover(replace(profile, confirmed=False), entries, history, context, {})
    monkeypatch.setattr(season, "NOW", season.NOW+timedelta(minutes=5))
    context["now"] = season.NOW
    capture(b, None)
    refreshed, = daily.discover(profile, entries, history, context, {})
    assert cue.receipt != refreshed.receipt and question.version == refreshed.reading().version
    context["checks"][a]["filing_comparison_incomplete"] = True
    assert not daily.discover(profile, entries, history, context, {})


def test_daily_and_guided_session_do_not_reopen_stale_pending_evidence(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    before = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, before.positions, project_root=tmp_path, as_of=before.as_of, confirmed=True)
    monkeypatch.setattr(season, "NOW", _NOW)
    _, context, versions, entries, capture = _during_season(monkeypatch)
    third = profile.positions[2]
    entries.append(replace(entries[-1], ticker=third.ticker, sec_cik=third.sec_cik))
    for key, fields in context["checks"].items():
        checks[key].update(fields, last_split=None, price_status="stale")

    def research(warn, issuers, scope, *, history=None):
        if history is not None:
            history.update(versions)
        return {k: saves[0] for k, saves in versions.items()}, context["inventories"], set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    monkeypatch.setattr(daily.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    app = _open(tmp_path)
    label = "Compare staggered sales results · 2026-03-31"
    assert "Check pending 10-Q" in _daily(app) and "Test demand." not in _daily(app)
    _widget(app.button, label).click().run()
    assert _table(app, window.TITLE)[0][-1] == "My estimate or tie"
    assert _table(app, window.DETAIL)[2][1] == "Check model and filings"
    assert _table(app, window.DETAIL)[3][1] == "No matching lock"
    app.radio(key="hp-section").set_value("Overview").run()
    app.button(key="hp-reading-start").click().run()
    _select(app, label)
    capture(profile.positions[1].identity, 108)
    _widget(app.button, "Check the reporting window").click().run()
    assert not _table(app, window.TITLE)
    assert any("reporting window changed" in w.value for w in app.warning)
    app.button(key="hp-reading-back").click().run()
    assert not app.exception and "Check pending 10-Q" not in _daily(app)
