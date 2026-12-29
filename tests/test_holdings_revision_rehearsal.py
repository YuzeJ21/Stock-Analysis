"""Use the same completed-year decision in a forecast preview and the later open window."""
from datetime import date, datetime
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_revision_rehearsal as rehearsal
from test_holdings_business_review import _table, _widget
from test_holdings_draft_benchmark import FICT, _held, _panel, _record, forecasts, load_position_profile
from test_holdings_open_benchmark import _app, benchmark
from dataclasses import replace
from src.holdings_fundamentals import quarter_sources
from test_holdings_draft_benchmark import _saves, KEY, NOW, memory
from test_holdings_revision_learning import _quarter
from test_holdings_open_benchmark import Position, PositionProfile


def _setup(monkeypatch):
    context, saves, prior = _saves(monkeypatch)
    saves[1] = _quarter(monkeypatch, "2025-03-31", 5, .121)
    context["snapshots"] = quarter_sources({KEY: saves[0]}, {KEY: saves})
    draft = replace(prior, start="2026-01-01", end="2026-03-31", usd="114", saved_at=NOW.isoformat())
    profile = PositionProfile((Position(*KEY, 1),), "2026-03-16", True, (), "test")
    return context, saves, prior, draft, profile


def test_open_forecast_excludes_the_unknown_quarter_and_cannot_replay_a_zero_remainder(tmp_path, monkeypatch):
    context, saves, prior, draft, profile = _setup(monkeypatch)
    case = memory.compare(profile, [prior], draft, context, {}, saves, at_lock=True)
    rows = rehearsal.alternatives(draft, case)
    assert rows["DCF mix"].current == Fraction("380.80")
    assert rows["My estimate"].current == Fraction("375.60")
    assert rows["My estimate"].revised == Fraction("375.60") * Fraction("341.92") / Fraction("318.2")
    assert list(rehearsal.alternatives(replace(draft, usd="489.6"), case)) == ["DCF mix"]
    assert replace(rows["My estimate"], adjustment=0).hurdle == "Always tied"
    assert replace(rows["My estimate"], adjustment=Fraction(-1, 2)).hurdle == "At most $281.69"
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: ((prior, draft), "test"))
    app = AppTest.from_function(_app, default_timeout=20)
    app.session_state.args = profile, tmp_path, context, {KEY: saves}, {}
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Open forecasts").run()
    assert [r[-1] for r in _table(app, rehearsal.TITLE)] == ["At least $389.86", "At least $389.60"]
    del saves[1]
    app.run()
    assert not _table(app, rehearsal.TITLE) and any("Year-ago model" in line.value for line in app.text)


def test_changed_revision_requires_renewed_review_even_with_identical_current_model(tmp_path, monkeypatch):
    context, saves, prior, _, _ = _setup(monkeypatch)
    tracked = _held(tmp_path)
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    monkeypatch.setattr(forecasts, "_now", lambda: datetime.fromisoformat(prior.saved_at))
    _record(tmp_path, entry=prior)
    original = forecasts.expectations(tmp_path)
    monkeypatch.setattr(forecasts, "_now", lambda: NOW)
    monkeypatch.setattr(memory, "list_research_contexts", lambda **kw: saves)
    app = AppTest.from_function(_panel, default_timeout=25)
    app.session_state.inputs = dict(issuers=[FICT], today=NOW.date(), snapshots=context["snapshots"],
                                    checks=context["checks"], profile_key="local", project_root=tmp_path,
                                    confirmed=True, profile=profile, inventories=context["inventories"],
                                    coverage=context["coverage"])
    app.run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2026, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2026, 3, 31))
    app.run()
    _widget(app.text_input, "My expectation in full USD").input("114")
    _widget(app.button, "Preview before locking").click().run()
    assert [r[2] for r in _table(app, rehearsal.TITLE)] == ["+$15.52", "+$23.72"]
    assert forecasts.expectations(tmp_path) == original
    saves[1] = _quarter(monkeypatch, "2025-03-31", 5, .14)
    _widget(app.button, "Save my expectation").click().run()
    assert not app.exception and any("Preview" in w.value for w in app.warning)
    assert forecasts.expectations(tmp_path) == original
