"""Reopen a disputed sales revision without storing its raw private evidence in navigation."""
from dataclasses import replace

from src import holdings_daily_revisions as daily, holdings_expectations, holdings_intelligence, holdings_review_ui
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_daily import _daily
from test_holdings_daily_session import _select
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_revision_evidence import _follow_up, evidence, KEY


def test_no_assignment_for_supported_revision_and_no_values_in_a_challenge(monkeypatch):
    def inputs(values):
        (profile, context, versions, entries, _), _, _ = _follow_up(monkeypatch, values)
        return profile, entries, versions, context, {}

    assert not daily.discover(*inputs([100]))
    args = inputs([140, 100])
    cue, = daily.discover(*args)
    question = cue.reading()
    assert question.holdings == ("FICT",)
    assert all(term not in repr(question) for term in ("Test demand.", "$117.00", "sec.gov", "489.60", "2026-05-04"))
    changed = replace(args[0], revision="another sheet")
    fresh, = daily.discover(changed, *args[1:])
    assert cue.receipt != fresh.receipt and fresh.reading().version == question.version
    assert not daily.discover(replace(changed, confirmed=False), *args[1:])
    args[3]["checks"][KEY]["filing_comparison_incomplete"] = True
    assert not daily.discover(*args)


def test_daily_route_opens_evidence_directly_and_stale_guided_review_expires(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    before = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, before.positions, project_root=tmp_path, as_of=before.as_of, confirmed=True)
    (_, context, versions, entries, _), _, _ = _follow_up(monkeypatch, [140, 100], now=_NOW)
    for key, fields in context["checks"].items():
        checks[key].update(fields, last_split=None, price_status="stale")

    def research(warn, issuers, scope, *, history=None):
        if history is not None:
            history.update(versions)
        return {k: saves[0] for k, saves in versions.items()}, context["inventories"], set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    monkeypatch.setattr(holdings_expectations, "expectations", lambda root: (tuple(entries), "test"))
    app = _open(tmp_path)
    title = "Recheck the sales revision · 2026-03-31"
    assert "Later sales challenge" in _daily(app) and "Test demand." not in _daily(app)
    _widget(app.button, title).click().run()
    assert _table(app, evidence.TITLE)[0][-1] == "Improved against both"
    assert _table(app, evidence.DETAIL)[0][-1] == "Worse against both"
    assert not any(c.label == evidence.OPEN for c in app.checkbox)
    app.radio(key="hp-section").set_value("Overview").run()
    app.button(key="hp-reading-start").click().run()
    _select(app, title)
    del versions[KEY][2]
    _widget(app.button, "Check the later filings").click().run()
    assert not _table(app, evidence.TITLE) and any("sales revision changed" in w.value for w in app.warning)
