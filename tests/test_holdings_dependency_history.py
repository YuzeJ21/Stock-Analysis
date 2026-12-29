"""Two dated descriptions of a fictional dependency, including a departed and a new issuer."""
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

from streamlit.testing.v1 import AppTest

from src import holdings_hypothesis_ui as ui, holdings_hypothesis_store as store
from src.holdings_drivers import _displayed_evidence
from src.holdings_profile import Position, PositionSnapshot
from test_holdings_analytics import DAYS, TODAY, _check
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary, _view
from test_holdings_profile import _add, _save
from test_holdings_scenarios import STOCKS


def test_explain_link_changes_separately_from_prices_and_departures(tmp_path, monkeypatch):
    a, b, c = current = tuple(replace(p, shares=1) for p in STOCKS[:3])
    former = Position("OLD", "0000000005", 1)
    for p in current:
        tracked = _add(tmp_path, *p.identity)
    profile = _save(tmp_path, tracked, current, as_of=DAYS[-1])
    opening = PositionSnapshot((a, b, former), DAYS[0], True)
    profile = replace(profile, history=(opening, *profile.history))
    now = datetime.combine(TODAY, time(22), timezone.utc)
    question = "Infrastructure spending across holdings"
    summaries = {p.identity: _summary("Capital spending increased.") for p in current}
    evidence = _displayed_evidence(question, summaries.keys(), summaries)
    ideas = []
    for members, stamp in (((b, former), now - timedelta(days=40)), ((b, c), now - timedelta(minutes=10))):
        links = tuple(store.HypothesisLink(*p.identity, "Supplier", "Revenue falls YoY.",
                                           evidence.get(p.identity, "a"*64)) for p in members)
        ideas.append(store.Hypothesis(question, "Orders slow.", links, stamp.isoformat()))
    monkeypatch.setattr(store, "load_hypotheses", lambda root: (tuple(ideas), (1,)))
    monkeypatch.setattr(ui, "load_hypotheses", store.load_hypotheses)
    checks = {p.identity: dict(_check(p, [(d, 100 if d != DAYS[-1] else level) for d in DAYS]), last_split=None)
              for p, level in zip((*current, former), (140, 100, 160, 60), strict=True)}
    app = AppTest.from_function(_view, default_timeout=15)
    for key, value in dict(issuers=tracked, summaries=summaries, root=str(tmp_path), revision=profile.revision,
                           now=now, sheet=profile, checks=checks).items():
        app.session_state[key] = value
    app.run()
    _widget(app.checkbox, "Explain a change in who shares a dependency").check().run()
    _widget(app.selectbox, "Later description with current disclosures").select_index(0).run()
    _widget(app.selectbox, "Earlier description to compare").select_index(0).run()
    assert any("Retrospective scenario" in w.value for w in app.caption)
    _widget(app.checkbox, "I consider these descriptions the same underlying dependency").check().run()
    title = "Why the dependency weight changed"
    assert not _table(app, title)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    assert [r[1] for r in _table(app, title)] == ["66.67%", "53.33%", "25.00%", "65.00%", "—"]
    assert _table(app, title)[-1][-1] == "−1.67 pp"
    rows = _table(app, "Companies behind the change in links")
    assert rows[-1] == ["OLD", "Left holdings", "0.00%", "0.00 pp"]
    assert rows[1] == ["CCC", "New holding and link", "40.00%", "+40.00 pp"]
    checks[former.identity]["closes"][0] = DAYS[0], 120
    app.run()
    assert not _table(app, title)
    assert not _widget(app.checkbox, "I consider these descriptions the same underlying dependency").value
    del checks[former.identity]
    app.run()
    assert not _table(app, title) and any("opening holdings" in w.value for w in app.caption)
