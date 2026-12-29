"""The comparison ends with the last uninterrupted pair of disclosures."""
from dataclasses import replace
from datetime import timedelta
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_profit_test as profit, holdings_shared_profit as shared
import test_holdings_reporting_window as season
import test_holdings_revision_evidence as fixtures
from test_holdings_open_benchmark import _idea, _table


def _paired(monkeypatch, peer):
    make = fixtures._context

    def stronger(change):
        def update(facts, filings):
            change(facts, filings)
            for row in facts["OperatingIncomeLoss"]["units"]["USD"]:
                if row["end"] == "2026-03-31" and row["filed"] == "2026-05-04":
                    row.update(val=13)
        return make(update)

    for module in (season, fixtures):
        monkeypatch.setattr(module, "_context", stronger)
    data, _, _ = fixtures._follow_up(monkeypatch, [140, 100], peer=peer)
    profile, context, history, entries, _ = data
    filed = season.window.readings(profile, entries, season.PERIOD, context, history, {})
    group = _idea(profile.positions[:2], season.NOW-timedelta(days=60))
    return (group,), filed, {k: profit.measure(v.result) for k, v in filed.items()}


def _app():
    import streamlit as st
    from src.holdings_shared_profit import render
    render(st, *st.session_state.data, "paired")


def test_smaller_decline_leads_and_unpaired_third_quarter_stays_out(monkeypatch):
    groups, filed, cases = _paired(monkeypatch, [100])
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.data = groups, filed, cases
    app.run()
    assert not app.exception
    assert _table(app, shared.TREND) == [
        ["2026-03-31", "−3.16 pp", "+1.11 pp", "−4.27 pp", "MOCK", "Opening"],
        ["2026-06-30", "−4.29 pp", "−2.00 pp", "−2.29 pp", "MOCK", "Narrowed"]]
    assert len([b for b in app.get("link_button") if "Filed 10-Q" in b.proto.label]) == 4
    assert shared.WAIT in [c.value for c in app.caption]
    peer = groups[0].links[1].identity
    changed = replace(filed[peer], result=replace(filed[peer].result, following=()))
    app.session_state.data = groups, {**filed, peer: changed}, cases
    app.run()
    assert not app.exception and not _table(app, shared.TREND) and _table(app, shared.TITLE)
    assert shared.WAIT in [c.value for c in app.caption]


def test_either_first_disclosure_must_precede_the_next_pair_and_no_skipping(monkeypatch):
    groups, filed, _ = _paired(monkeypatch, [160, 100])
    one, two = (filed[k.identity].result for k in groups[0].links)
    gaps = [shared.change(a)-shared.change(b) for a, b in shared.aligned(one, two)]
    assert [shared.compared(gaps[0], g) for g in gaps] == ["Unchanged gap", "Reversed", "Tied"]
    assert shared.compared(0, -1) == "Separated after tie"
    assert shared.compared(-1, -1-Fraction(1, 100000)) == "Widened"
    (old, new), third = one.following
    for pair in ((old, replace(new, accepted_at=two.report.accepted_at)),
                 (old, replace(new, period=replace(new.period, end="2026-06-29"))),
                 (old, replace(new, conflicts=frozenset([one.entry.basis])))):
        first = replace(one, following=(pair, third))
        assert len(tuple(shared.aligned(first, two))) == 1
    assert not list(shared.aligned(one, one))
