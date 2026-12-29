"""Same sales surprise, opposite profit results, with no implicit links or hindsight."""
from dataclasses import replace
from datetime import timedelta
import json

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_profit_test as profit, holdings_shared_profit as shared
from test_holdings_filing_impact import PERIOD, _ready, _table, _widget, window
from test_holdings_open_benchmark import _app, _displayed_evidence, _idea, _summary, benchmark, store
import test_holdings_reporting_window as season


def _diverge(monkeypatch):
    data = _ready(monkeypatch)
    profile, context, history, entries, capture = data
    first, second, *_ = profile.positions
    make = season._context

    def stronger(change):
        def update(facts, filings):
            change(facts, filings)
            facts["OperatingIncomeLoss"]["units"]["USD"][-1].update(val=13)
        return make(update)

    monkeypatch.setattr(season, "_context", stronger)
    capture(second.identity, 117)
    notes = {p.identity: _summary("Capital spending increased.") for p in profile.positions}
    evidence = _displayed_evidence("Infrastructure spending across holdings", notes, notes)
    group = _idea((first, second), context["now"]-timedelta(days=60), evidence)
    return profile, context, history, entries, notes, group


def test_requires_an_actual_shared_link_and_both_locks_before_either_filing(monkeypatch):
    profile, context, history, entries, _, group = _diverge(monkeypatch)
    filed = window.readings(profile, entries, PERIOD, context, history, {})
    x, y = (p.identity for p in profile.positions[:2])
    cases = {k: profit.measure(r.result) for k, r in filed.items()}
    assert list(shared.matches((group,), filed, cases)) == [(1, x, y)]
    assert not list(shared.matches((replace(group, saved_at=entries[1].saved_at),), filed, cases))
    extra = replace(group.links[-1], ticker="SAMP", sec_cik="0000007755")
    overlaps = tuple(replace(group, links=(link, extra)) for link in group.links)
    assert not list(shared.matches(overlaps, filed, cases))
    late = replace(filed[y].entry, saved_at=entries[1].saved_at)
    # Use a different signal date to exercise simultaneous disclosure without manufacturing an invalid lock.
    early = replace(filed[x].result.report, accepted_at=season._utc_timestamp(late.saved_at))
    changed = replace(filed[x], result=replace(filed[x].result, report=early))
    assert not list(shared.matches((group,), {x: changed, y: filed[y]}, cases))
    assert not list(shared.matches((group,), filed, {x: cases[x], y: replace(cases[y], actual=cases[x].actual)}))


def test_reviewed_reporting_window_can_challenge_only_the_four_disclosed_results(tmp_path, monkeypatch):
    profile, context, history, entries, notes, group = _diverge(monkeypatch)
    monkeypatch.setattr(store, "load_hypotheses", lambda root: ((group,), "test"))
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    packets = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: packets.append(json.loads(raw)) or "D mix")
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, context, history, notes
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Reporting window").run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([group.saved_at]).run()
    assert not _table(app, shared.TITLE)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    _widget(app.checkbox, "Compare reported sales with valuation and price changes").check().run()
    rows = _table(app, shared.TITLE)
    assert rows[0][-3:] == ["Below both", "Below both", "Above both"]
    assert rows[1][-3:] == ["Above both", "Below both", "Above both"]
    assert any("−0.25 pp or higher" in c.value for c in app.caption)
    _widget(app.checkbox, shared.ASK).check().run()
    _widget(app.text_input, "Competing explanation").input("A shift in customer mix.").run()
    assert not packets
    _widget(app.button, shared.BUTTON).click().run()
    assert not app.exception and len(packets) == 1
    assert len(packets[0]["passages"]) == 4
    assert all(v not in str(packets) for v in ("FICT", "MOCK", "Test demand.", "108.80", "114.00", "https:"))
    assert any("Question about MOCK" in t.value for t in app.text)
    entries[1] = replace(entries[1], usd="140")
    app.run()
    assert not _table(app, shared.TITLE) and not any("Question about MOCK" in t.value for t in app.text)
