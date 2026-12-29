"""Two DCF years and a real synthetic forecast save. No market data or provider required."""
from dataclasses import replace
from datetime import date, datetime, timezone
from fractions import Fraction

import test_online_research_tools
import test_reported_earnings
from streamlit.testing.v1 import AppTest

from src import holdings_draft_benchmark as memory, holdings_expectations as forecasts
from src.holdings_fundamentals import quarter_sources
from src.holdings_profile import load_position_profile
from test_holdings_business_review import _table, _widget
from test_holdings_completed_forecasts import _case, _context, _reports, _capture_dcf, _research, KEY, FICT
from test_holdings_expectations import _held, _record
from test_holdings_forecast_offsets import _first
from test_holdings_repeat_draft import _panel

NOW = datetime(2026, 3, 20, tzinfo=timezone.utc)


def _saves(monkeypatch):
    _, (_, revision, original), entry = _case(monkeypatch)
    with monkeypatch.context() as scoped:
        for module in (test_online_research_tools, test_reported_earnings):
            scoped.setattr(module, "NOW", datetime(2026, 3, 10, tzinfo=timezone.utc))
        raw = _context(_reports)
    latest = _capture_dcf(raw, .2)
    _, inv = _research(KEY, raw, NOW.isoformat())
    check = dict(filing_status="checked", filing_success_at=inv["observed_at"])
    saves = [latest, revision, original]
    context = dict(issuers={KEY: FICT}, checks={KEY: check}, coverage={KEY: "Checked"}, incomplete=set(),
                   inventories={KEY: inv}, now=NOW, snapshots=quarter_sources({KEY: latest}, {KEY: saves}))
    return context, saves, _first(entry)


def test_half_cents_ties_and_unverified_inputs_do_not_change_the_hurdle(monkeypatch):
    assert memory.closer(Fraction(10), Fraction(12)) == "At most $10.99"
    assert memory.closer(Fraction(12), Fraction(10)) == "At least $11.01"
    assert memory.closer(Fraction("12.01"), Fraction(10)) == "At least $11.01"
    assert memory.closer(Fraction(10), Fraction(10)) == "Always tied"
    assert memory.closer(Fraction(10), Fraction(31, 3)) == "At most $10.16"
    context, saves, prior = _saves(monkeypatch)
    draft = replace(prior, start="2026-01-01", end="2026-03-31", usd="114", saved_at=NOW.isoformat())
    from src.holdings_profile import PositionProfile
    profile = PositionProfile((), "2026-03-10", True, (), "test")
    assert not memory.compare(profile, (prior,), replace(draft, saved_at=saves[0]["saved_at"]), context, {}, saves)
    assert not memory.compare(profile, (prior,), replace(draft, start="2026-01-03"), context, {}, saves)
    assert not memory.compare(profile, (prior,), draft, context, {}, saves[:2])
    assert not memory.compare(profile, (prior,), draft, dict(context, incomplete={KEY}), {}, saves)


def test_draft_recalls_offset_only_gain_and_rechecks_the_model_before_lock(tmp_path, monkeypatch):
    context, saves, entry = _saves(monkeypatch)
    tracked = _held(tmp_path)
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    monkeypatch.setattr(forecasts, "_now", lambda: datetime.fromisoformat(entry.saved_at))
    _record(tmp_path, entry=entry)
    original_record = forecasts.expectations(tmp_path)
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
    inspect, save = "Preview before locking", "Save my expectation"
    _widget(app.button, inspect).click().run()
    assert _table(app, memory.TITLE) == [
        ["2025-03-31", "$117.00", "$108.80", "+$8.20", "Filed $100.00"],
        ["2026-03-31", "$114.00", "$108.80", "+$5.20", "At least $111.41"]]
    assert any("only because errors cancelled" in c.value for c in app.caption)
    assert any("Both estimates are above" in c.value for c in app.caption)
    assert forecasts.expectations(tmp_path) == original_record
    # Losing the pre-lock version invalidates the comparison even though today's model still reproduces.
    original = saves.pop()
    _widget(app.button, save).click().run()
    assert not app.exception and any("Preview" in w.value for w in app.warning)
    assert forecasts.expectations(tmp_path) == original_record
    saves.append(original)
    _widget(app.button, inspect).click().run()
    _widget(app.button, save).click().run()
    assert not app.exception
    assert [row.usd for row in forecasts.expectations(tmp_path)[0]] == ["117", "114"]
