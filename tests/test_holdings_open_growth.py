"""Two same-direction estimates, different prior growth and a tightly scoped local question."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json

from streamlit.testing.v1 import AppTest

from src import holdings_open_benchmark as opened, holdings_open_growth as growth, holdings_passage_review as local
from test_holdings_business_review import _table, _widget
from test_holdings_completed_forecasts import _capture_dcf, _research
from test_holdings_open_benchmark import _data, _idea, NOW


def _scenario(monkeypatch):
    profile, context, history, entries = _data(monkeypatch)
    a, b, c, _ = profile.positions
    # The second business rose from 80 to 100. The first was flat at 100.
    raw = deepcopy(history[b.identity][0]["context"])
    basis = next(r for r in raw["business_trend"]["periods"] if r["period_end"] == "2024-03-31")
    basis["fields"]["revenue"]["value"] = 80
    latest, checked = _research(b.identity, raw, NOW.isoformat())
    history[b.identity] = [_capture_dcf(latest["context"], .2)]
    context["inventories"][b.identity] = checked
    calls = {}
    for p, lock in zip((a, b), entries[1:], strict=True):
        model = opened.compare(profile, entries, lock, context, {}, history[p.identity], at_lock=True)
        assert model
        calls[p.identity] = opened.Call(lock, model)
    group = _idea((a, b), NOW-timedelta(days=8))
    return (group,), calls, history, context


def test_no_pairs_across_links_after_lock_or_against_an_unmatched_quarter(monkeypatch):
    groups, calls, history, context = _scenario(monkeypatch)
    a, b = calls
    first, second = groups[0].links
    third = replace(second, ticker="SAMP", sec_cik="0000007755")
    overlaps = tuple(replace(groups[0], links=(v, third)) for v in (first, second))
    assert not list(growth.pairs(overlaps, calls))
    assert not list(growth.pairs([replace(groups[0], saved_at=calls[b].entry.saved_at)], calls))
    assert not list(growth.pairs(groups, {**calls, b: replace(calls[b], entry=replace(calls[b].entry, usd="105"))}))
    left = growth.growth(a, calls[a], history, context)
    right = growth.growth(b, calls[b], history, context)
    assert left.dates == right.dates
    assert left.amounts()[-2:] == (100, "Model mix") and right.amounts()[-2:] == (125, "My estimate")
    assert not growth.growth(a, calls[b], history, context)
    assert not growth.growth(b, calls[b], history, dict(context, incomplete={b}))


def _app():
    import streamlit as st
    from src.holdings_open_growth import render
    render(st, *st.session_state.inputs, "test")


def test_local_challenge_only_receives_explicit_text_and_four_facts_and_expires_on_edit(monkeypatch):
    data = _scenario(monkeypatch)
    original = deepcopy(data)
    packets = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: packets.append(json.loads(packet)) or "C timing")
    app = AppTest.from_function(_app, default_timeout=20)
    app.session_state.inputs = data
    app.run()
    _widget(app.checkbox, "Do these linked forecasts require a change in sales growth?").check().run()
    assert _table(app, growth.TITLE) == [
        ["FICT", "0.00%", "+14.00 pp", "+8.80 pp", "$100.00", "Model mix"],
        ["MOCK", "+25.00%", "−15.00 pp", "−16.20 pp", "$125.00", "My estimate"]]
    assert any("only one company" in c.value for c in app.caption)
    _widget(app.checkbox, "Challenge the shared explanation on this Mac").check().run()
    _widget(app.text_input, "Competing explanation").set_value("A temporary timing change.").run()
    assert not packets
    _widget(app.button, "Ask this Mac about the earlier growth").click().run()
    assert len(packets) == 1 and len(packets[0]["passages"]) == 4
    assert all(p not in str(packets[0]) for p in ("FICT", "MOCK", "sec.gov", "114.00", "108.80", "Test demand."))
    assert any("Question about MOCK for the quarter ended 2024-03-31" in t.value for t in app.text)
    _widget(app.text_input, "Competing explanation").set_value("A different mix of customers.").run()
    assert not any("Question about" in t.value for t in app.text)
    assert len(packets) == 1 and data == original
