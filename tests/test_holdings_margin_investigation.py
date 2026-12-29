"""Review, preserve and reopen a prospective margin comparison in the private journal."""
from dataclasses import replace
from datetime import date

from streamlit.testing.v1 import AppTest

from src import holdings_margin_investigation as investigate, holdings_portfolio_tests as journal
from src.holdings_profile import save_positions, load_position_profile
from test_holdings_profile import _path
from test_holdings_review_ui import portfolio as portfolio
from test_holdings_shared_profit import _diverge, _widget, PERIOD, window
from test_holdings_shared_profit_followup import _paired


def _app():
    import streamlit as st
    from src.holdings_filing_impact import render
    profile, root, context, history, group, filed = st.session_state.args
    render(st, profile, root, context, filed, {"Both": {k: None for k in filed}}, {}, "test-pair", history,
           groups=(group,))


def test_two_owner_tests_replay_the_forecasts_before_saving_and_reopen_together(tmp_path, portfolio, monkeypatch):
    tracked, _ = portfolio
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, sheet.positions, project_root=tmp_path, as_of="2025-11-03")
    original = _path(tmp_path).read_bytes()
    _, context, history, entries, _, group = _diverge(monkeypatch)
    filed = window.readings(profile, entries, PERIOD, context, history, {})
    now = context["now"]
    monkeypatch.setattr(journal, "_now", lambda: now)
    groups = [group]
    monkeypatch.setattr(journal.hypotheses, "_read", lambda fd: (groups, "links"))
    monkeypatch.setattr(investigate.forecasts, "_read", lambda fd: (entries, "locks"))
    retained = dict(history)
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kw: retained[kw["ticker"], kw["sec_cik"]])
    app = AppTest.from_function(_app, default_timeout=40)
    app.session_state.args = profile, tmp_path, context, history, group, filed
    app.run()
    assert not app.exception
    _widget(app.checkbox, investigate.OPEN).check().run()
    _widget(app.date_input, "Both companies’ next quarter ends").set_value(date(2026, 6, 30)).run()
    _widget(app.text_input, "Another explanation for the margin difference").input("Temporary pricing.")
    for name, verb in (("FICT", "rises"), ("MOCK", "falls")):
        _widget(app.selectbox, f"What would challenge the margin explanation for {name}?").select(
            f"Operating margin {verb} YoY.")
    app.run()
    _widget(app.checkbox, "Predict a margin range for each explanation and company").check().run()
    for name in ("FICT", "MOCK"):
        for field, amount in (("Original low", "7"), ("Original high", "9"),
                              ("Alternative low", "9"), ("Alternative high", "11")):
            _widget(app.text_input, f"{name} · {field}").input(amount)
    app.run()
    assert any("MOCK · Every result" in w.value for w in app.warning)
    _widget(app.date_input, "Review both margin tests on (ET)").set_value(date(2026, 8, 12)).run()
    assert _widget(app.button, investigate.SAVE).disabled
    _widget(app.checkbox, investigate.CONFIRM).check().run()
    lock = entries[1]
    entries[1] = replace(lock, usd="113")
    _widget(app.button, investigate.SAVE).click().run()
    assert not app.exception and not journal.load_tests(tmp_path, profile, now)[0]
    entries[1] = lock
    key = group.links[1].identity
    retained[key] = history[key][1:]
    _widget(app.button, investigate.SAVE).click().run()
    assert not app.exception and not journal.load_tests(tmp_path, profile, now)[0]
    retained[key] = history[key]
    groups.append(replace(group, links=(replace(group.links[0], evidence_sha256="d"*64), group.links[1]),
                          saved_at="2026-05-04T17:15:00Z"))
    _widget(app.button, investigate.SAVE).click().run()
    assert not app.exception and not journal.load_tests(tmp_path, profile, now)[0]
    groups.pop()
    _widget(app.button, investigate.SAVE).click().run()
    assert not app.exception
    plans, lessons, _ = journal.load_tests(tmp_path, profile, now)
    assert len(plans) == 1 and not lessons and original == _path(tmp_path).read_bytes()
    ref, plan = next(iter(plans.items()))
    assert isinstance(plan, journal.RangeInvestigation) and plan.predictions[1].other_high == "11"
    assert plan.identities == tuple(link.identity for link in group.links)
    assert [link.test for link in plan.links] == list(investigate.TESTS)
    assert all(link.start == "2026-04-01" and link.end == "2026-06-30" for link in plan.links)
    assert len(plan.opening) == 7 and all("operating margin 10%" in text for text in plan.opening[-2:])
    assert "114.00" in plan.opening[1] and "13.00" in plan.opening[4]
    assert not journal.due_tests(tmp_path, profile, dict(now=now))
    next(b for b in app.button if b.label.startswith("Open saved margin tests")).click().run()
    assert app.session_state["hp-section"] == "Business review"
    assert app.session_state["hp-portfolio-focus"] == (profile.revision, ref, None)


def test_cannot_turn_a_staggered_pair_into_a_shared_future_call(monkeypatch):
    (group,), filed, _ = _paired(monkeypatch, [100])
    first, second = (filed[link.identity].result for link in group.links)
    assert not investigate._initial(group, (first, second))
    current = replace(first, following=first.following[:1])
    latest, notes = investigate._initial(group, (current, second))
    assert latest[0].current.period.end == "2026-06-30"
    assert len(notes) == 5 and all("2026-06-30" in s and "2026-03-31" in s for s in notes[2::2])


def test_a_flat_margin_at_either_endpoint_is_outside_a_strict_challenge():
    rises, falls = investigate.TESTS
    assert investigate.challenges(rises, -5, -6, -5) == "None"
    assert investigate.challenges(rises, -5, -5, -4) == "Some"
    assert investigate.challenges(falls, -5, -6, -5) == "Some"
    assert investigate.challenges(falls, -5, -5, -4) == "None"
