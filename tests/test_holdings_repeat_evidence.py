"""Fictional DCF scenarios and paired 10-Qs around a save, with no device or provider calls."""
from dataclasses import replace
from decimal import Decimal
import json
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_repeat_evidence as evidence
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_sales_pace import compare
from src.research_thesis_journal import append_journal_entry
from test_holdings_business_review import _table, _widget
from test_holdings_sales_pace import _example, KEY
from test_holdings_valuation_memory import _note, _thesis


def test_save_boundary_and_zero_prior_mix_cannot_create_new_evidence():
    case, *rest = _example()
    pace = compare(case, *rest)
    updated = replace(case, saved=case.year.reports[1].accepted_at.isoformat())
    post = evidence.check(updated, pace, Decimal(500), new_only=True)
    assert (post.actual, post.original, post.replay, post.closer) == (130, 115, 125, "Repeat")
    assert evidence.check(updated, pace, Decimal(500), new_only=False).closer == "Saved"
    assert evidence.check(updated, pace, Decimal(580), new_only=True).closer == "Tied"
    assert evidence.check(updated, pace, case.target, new_only=True).closer == "Same path"
    empty = replace(pace, pairs=(*pace.pairs[:-1], replace(pace.pairs[-1], previous=Decimal(0))))
    assert evidence.check(updated, empty, Decimal(500), new_only=True) is None
    assert evidence.check(replace(case, saved=case.year.reports[-1].accepted_at.isoformat()),
                          pace, Decimal(500), new_only=True) is None


def _panel():
    import streamlit as st
    from src.holdings_repeat_evidence import render

    render(st, **st.session_state.data)


def test_only_new_filed_quarters_and_explicit_pre_save_drafts_reach_the_local_challenge(tmp_path, monkeypatch):
    case, issuer, source, inventory, now = _example()
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: calls.append(json.loads(packet)) or "A persistence")
    monkeypatch.setattr(evidence, "_prices", lambda *_: ({KEY[0]: Decimal(4), "NOCASE": Decimal(1)}, "2025-11-04"))
    path = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    thesis = _thesis(issuer.ticker)
    for row in (thesis, _note(thesis, "first", "2025-08-12T12:00:00Z", "Orders repeat.", "assumption"),
                _note(thesis, "other", "2025-08-14T12:00:00Z", "Orders moved forward.", "counter_thesis"),
                _note(thesis, "second", "2025-10-01T12:00:00Z", "Larger customers.", "assumption"),
                _note(thesis, "later", "2025-11-04T12:00:00Z", "Later hindsight.", "assumption")):
        append_journal_entry(path, row)
    original = path.read_bytes()
    annual = SimpleNamespace(start=case.base_start, facts={"revenue": SimpleNamespace(value=400)})
    verified = SimpleNamespace(saved="2025-10-17T12:00:00Z", annual=annual, filing=case.filing, inventory=inventory,
                               inputs=dict(fcf_margin=.15, wacc=.1, terminal_growth=.03),
                               model=dict(assumptions=dict(growth_path=[.15]), enterprise_value=500))
    data = dict(profile=SimpleNamespace(revision="v"), root=tmp_path, context=dict(issuers={KEY: issuer}, checks={},
                now=now), history={KEY: (source,)}, interims={KEY: case.year}, cases={KEY[0]: verified},
                results={KEY[0]: SimpleNamespace(revised=Decimal(500))},
                outcomes={KEY[0]: SimpleNamespace(saved="2025-09-01T00:00:00Z")}, name=KEY[0])
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = data
    app.run()
    title = "Sales evidence since the current model was saved"
    assert _table(app, title)[0][3:] == ["Saved", "1", "$130.00", "$115.00", "$125.00", "Repeat"]
    assert _table(app, "Stock exposure to the closer path since the save")[1][-1] == "80.00%"
    _widget(app.checkbox, "Challenge my reasoning with these new filings").check().run()
    recall = "Recall the thesis available at that save"
    _widget(app.checkbox, recall).check().run()
    assert not calls and _widget(app.text_input, "Reasoning to retest").value == "Orders repeat."
    _widget(app.button, "Ask this Mac about the new filings").click().run()
    packet, = calls
    assert packet["passages"] == [dict(id="A", date="2025-11-03", text="Quarterly sales from 2025-07-01 to "
        "2025-09-30 were $130.00. Sales from 2024-07-01 to 2024-09-30 were $100.00.")]
    assert all(text not in str(packet) for text in (issuer.ticker, "Later hindsight", "Larger customers", "125.00"))
    assert any("Question about the quarter ended" in w.value for w in app.text)
    _widget(app.selectbox, "Read reasoning before this save").select_index(1).run()
    _widget(app.checkbox, recall).check().run()
    assert not any("Question about the quarter ended" in w.value for w in app.text)
    assert _widget(app.text_input, "Reasoning to retest").value == "Larger customers."
    verified.saved = case.year.reports[-1].accepted_at.isoformat()
    app.run()
    assert _table(app, title)[0][-1] == "Unknown" and not app.text_input and not app.get("link_button")
    assert len(calls) == 1 and original == path.read_bytes()
