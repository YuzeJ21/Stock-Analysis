"""Synthetic issuer links, cash claims and a persistence threshold at exact boundaries."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_capital_history as store, holdings_hypothesis_store as hypotheses
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_drivers import _displayed_evidence
from src.holdings_equity_stress import Capital
from src.holdings_profile import Position, PositionProfile
from src.holdings_repeat_links import boundary, _relative
from src.holdings_repeat_scenario import replay
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_linked_shortfalls import _idea
from test_holdings_repeat_scenario import _case_and_outcome, pair as pair, sales_pair as sales_pair


def test_only_operating_value_scales_and_a_nonpositive_start_never_registers_as_safe():
    row = SimpleNamespace(original=Decimal(100), temporary=Decimal(98), persistent=Decimal(90))
    claims = Capital("0", "40", "10", "Synthetic")
    operating = boundary(row, 10)
    assert operating.tick == 10000 and not boundary(row, 10.01).flagged
    equity = boundary(row, 10, claims)
    assert equity.tick == 5000 and _relative(operating, equity) == "Equity sooner"
    assert boundary(row, 10.0001, claims).tick == 5001
    assert boundary(row, 2).tick == 0
    assert _relative(operating, boundary(row, 10, replace(claims, claims="90"))) == "Residual exhausted"
    assert _relative(operating, boundary(row, 10, replace(claims, claims="100"))) == "Unknown"
    assert _relative(operating, boundary(row, 10, replace(claims, assets="60"))) == "EV only"


def _panel():
    import streamlit as st
    from src.holdings_repeat_links import render

    render(st, **st.session_state.data)


def test_overlap_is_counted_once_and_review_cannot_transfer_to_changed_evidence(tmp_path, sales_pair, monkeypatch):
    case, item, key, context, _ = _case_and_outcome(sales_pair)
    item = replace(item, growth=(.288,))
    result = replay(item, case)
    names = (Position(*key, 1), Position("LEFT", "0000001011", 1), Position("RIGHT", "0000001012", 1))
    profile = PositionProfile(names, "2026-10-29", True, (), "test")
    summaries = {p.identity: _summary("Capital spending increased.") for p in names}
    evidence = _displayed_evidence("Infrastructure spending across holdings", summaries, summaries)
    before = _utc_timestamp(item.saved) - timedelta(days=1)
    links = (_idea(names[:2], before, evidence), _idea(names[::2], before+timedelta(days=2), evidence))
    monkeypatch.setattr(hypotheses, "load_hypotheses", lambda root: (links, (1,)))
    entry = store.Entry(*key, case.annual.end, case.snapshot_id, case.snapshot_sha256, case.saved,
                        "0", "350", "10", "Dated test claims.", case.saved)
    saved = [replace(entry, snapshot_sha256="a"*64, basis="Unrelated basis."), entry]
    monkeypatch.setattr(store, "history", lambda root: (saved, (1,)))
    data = dict(profile=profile, root=tmp_path, summaries=summaries, now=context["now"], cases={"FICT": case},
                results={"FICT": result}, outcomes={"FICT": item}, values={"FICT": Decimal(50), "LEFT": Decimal(30),
                "RIGHT": Decimal(20)}, day="2026-10-30", limit=5.)
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = data
    app.run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([g.saved_at for g in links]).run()
    title = "Stock exposure if linked sales errors repeat"
    assert not _table(app, title)
    consent = "I reviewed the business links and current disclosures"
    _widget(app.checkbox, consent).check().run()
    assert _table(app, title)[-1][5] == "100.00%"
    _widget(app.selectbox, "FICT · Recall a version on this model").select(entry.saved_at).run()
    assert _table(app, title)[-1] == ["All selected once", "Common equity", "100.00%", "0.00%",
                                      "50.00%", "50.00%", "100.00%"]
    row = _table(app, "How long must the error persist to cross the threshold?")[0]
    assert row[:4] == ["FICT", "#1 + #2", "#1", "No crossing"] and row[-1] == "Equity only"
    assert _table(app, "Assumed common equity per company share")[0][1] == "$11.27"
    data["limit"] = 6.
    app.run()
    assert not _table(app, title)
    _widget(app.checkbox, consent).check().run()
    saved.pop()
    app.run()
    assert not _table(app, title)
    _widget(app.checkbox, consent).check().run()
    assert not app.selectbox and _table(app, title)[-1][5] == "100.00%"
    summaries[key] = _summary("Capital spending declined.")
    app.run()
    assert not _table(app, title) and not _table(app, "Assumed common equity per company share")
