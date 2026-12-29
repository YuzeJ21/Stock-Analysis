"""Review a similar decision privately against synthetic, dated 10-Q pairs."""
from dataclasses import replace
import json

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.holdings_decision_memory import recall
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_review_ui import _NOW
from test_holdings_watchlist_fit import _linked_quarters, _research


def _panel():
    import streamlit as st
    from src.holdings_decision_memory import render_recall

    render_recall(st, **st.session_state.inputs)


def _inputs():
    snapshot, inventory = _research(KEY, _context(_linked_quarters), _NOW.isoformat())
    context = dict(issuers={KEY: FICT}, inventories={KEY: inventory}, snapshots={KEY: snapshot},
                   checks={KEY: dict(filing_status="checked", filing_success_at=_NOW.isoformat())},
                   incomplete=set(), now=_NOW, coverage={KEY: "Checked"})
    plans, history = {}, {}
    for i, test in enumerate(("Revenue falls YoY.", "Revenue rises YoY.")):
        link = journal.Link(*KEY, "Original role", test, "2025-07-01", "2025-09-30")
        plan = journal.Investigation("Private view.", "Private alternative.", (link,), "2025-11-20",
                                     "a"*64, "2025-06-18T12:00:00Z", ("Original report.",))
        ref = journal.reference(plan)
        observation = journal.observe(plan, link, **context)
        plans[ref] = plan
        history[ref, KEY] = journal.Judgment(ref, *KEY, observation.evidence, observation.reading,
                                             "Look for contract timing.", f"2025-11-2{i}T15:00:00Z",
                                             "Revise my explanation", "Check renewals.", "Earlier case.",
                                             ("Private estimate.",), ("Private valuation.",), ())
    next_test = journal.Link(*KEY, "New role", "Revenue falls YoY.", "2027-01-01", "2027-03-31")
    return dict(plans=plans, history=history, links=[next_test], context=context,
                explanation="Renewals support sales.", alternative="Payments moved forward.", scope="fictional")


def test_prior_decision_is_inspectable_and_only_selected_public_results_reach_local_selector(monkeypatch):
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: calls.append(json.loads(raw)) or "A timing")
    app = AppTest.from_function(_panel)
    inputs = _inputs()
    app.session_state.inputs = inputs
    app.run().checkbox[0].check().run()
    assert not app.exception and not calls
    assert any("Look for contract timing" in t.value for t in app.text)
    assert len(app.multiselect[0].options) == 1
    app.selectbox[1].select_index(1).run()
    assert any("direction that would challenge" in c.value for c in app.caption)
    app.selectbox[1].select_index(0).run()
    app.multiselect[0].set_value([0]).run()
    assert not calls
    app.button[0].click().run()
    assert not app.exception and len(calls) == 1
    selected = calls[0]["passages"]
    assert len(selected) == 1 and selected[0]["date"] == "2025-11-03"
    assert "Revenue rose YoY" in selected[0]["text"] and "Private" not in str(calls) and "contract timing" not in str(calls)
    assert any("Suggested comparison" in t.value for t in app.text)
    inputs["context"]["incomplete"] = {KEY}
    app.session_state.inputs = inputs
    app.run()
    assert not app.exception and not app.multiselect and not app.get("link_button") and len(calls) == 1
    assert any("historical memory only" in w.value for w in app.warning)
    assert not any("Suggested comparison" in t.value for t in app.text)


def test_recall_rejects_other_issuer_different_measures_and_overlapping_periods():
    inputs = _inputs()
    link = inputs["links"][0]

    def find(**fields):
        return recall(inputs["plans"], inputs["history"], replace(link, **fields), inputs["context"])

    assert [r.eligible for r in find()] == [True, False]
    assert not find(sec_cik="0000002222")
    assert not find(test="Net income falls YoY.")
    assert not find(start="2025-08-01", end="2025-10-31")
    assert not any(r.eligible for r in find(test="Revenue falls QoQ."))
