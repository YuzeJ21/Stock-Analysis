"""Sales and valuation checks for an owner who has never locked a forecast."""
from dataclasses import replace
from datetime import date, datetime
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_draft_sales_plan as plans, holdings_guidance as guidance
from test_holdings_draft_benchmark import (
    FICT, KEY, NOW, _held, _panel, _saves, _table, _widget, forecasts, load_position_profile, memory,
)
from test_holdings_filing_decision import _guides


def test_quarterly_requirement_includes_earlier_sales_and_the_strict_review_edge():
    plan = plans.Plan(Fraction(440), Fraction("0.10"), Fraction(85), Fraction(200))
    assert plan.hurdle == 135
    entry = forecasts.Expectation(*KEY, "2026-04-01", "2026-06-30", "Revenues", "130",
                                  "2026-05-20T11:00:00Z", review_when="Below", review_usd="125")
    assert plan.quiet_miss(entry).description == "$125.00 to $134.99"
    assert not plan.quiet_miss(replace(entry, review_usd="135")).possible
    assert plan.requirement(130) == ("$225.00", "+12.50%")
    assert plan.requirement(356) == ("Above target by $1.00", "—")
    assert replace(plan, remaining_base=0).requirement(130) == ("$225.00", "—")
    assert replace(plan, filed=Fraction("84.999")).quiet_miss(entry).high == 13500


def _first(tmp_path, monkeypatch):
    context, saves, _ = _saves(monkeypatch)
    tracked = _held(tmp_path)
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    monkeypatch.setattr(forecasts, "_now", lambda: NOW)
    monkeypatch.setattr(memory, "list_research_contexts", lambda **kw: list(saves))
    record = replace(_guides(KEY)[0], low="120", high="125")
    with monkeypatch.context() as scoped:
        scoped.setattr(guidance, "_now", lambda: datetime.fromisoformat(record.saved_at))
        guidance._save(tmp_path, profile.revision, None, record)
    monkeypatch.setattr(guidance, "_now", lambda: NOW)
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
    _widget(app.selectbox, "Revisit if reported amount is").select("Below")
    _widget(app.text_input, "Review threshold in full USD").input("105")
    _widget(app.button, "Preview before locking").click().run()
    return app, saves


def test_first_preview_checks_both_guidance_endpoints_then_revalidates_before_save(tmp_path, monkeypatch):
    app, saves = _first(tmp_path, monkeypatch)
    rows = _table(app, plans.TITLE)
    assert rows[0] == ["My draft", "$114.00", "$375.60", "+7.31%", "Quiet", "+0.07%", "+1.06%"]
    assert rows[2][4:] == ["Review", "−0.12%", "−1.80%"]
    assert [r[1] for r in rows[3:]] == ["$120.00", "$125.00"]
    assert any("$105.00 to $108.79" in t.value for t in app.text)
    assert any("$111.41 to $116.99" in t.value for t in app.text)
    assert not _table(app, memory.TITLE)
    assert not forecasts.expectations(tmp_path)[0]
    original = saves.pop(0)
    _widget(app.button, "Save my expectation").click().run()
    assert not app.exception and any("Preview" in w.value for w in app.warning)
    assert not forecasts.expectations(tmp_path)[0]
    saves.insert(0, original)
    _widget(app.button, "Preview before locking").click().run()
    _widget(app.button, "Save my expectation").click().run()
    assert not app.exception
    assert [(e.usd, e.review_usd) for e in forecasts.expectations(tmp_path)[0]] == [("114", "105")]
