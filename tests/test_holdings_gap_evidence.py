"""An operating review around a personal note uses distinct, dated 10-Q evidence."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import json

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local
from src.holdings_gap_evidence import _nearest, evaluate
from src.holdings_gap_memory import Note
from src.holdings_hypothesis_store import HypothesisLink, Hypothesis
from src.holdings_sessions import adjacent_session, close_time, trailing_sessions
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import _record, _history, FICT, OTHER, KEY
from test_holdings_review_ui import _NOW

_SAVED = "2025-08-18T01:00:00+00:00"
_LINK = HypothesisLink(*KEY, "Customer.", "Revenue rises QoQ.", "a"*64)


def test_earlier_and_first_later_reports_do_not_skip_ties_amendments_or_incomplete_checks():
    record = replace(_record(_history), coverage="Checked")
    scope = {KEY: (FICT, None, lambda: record)}
    a, b = (evaluate(_LINK, _SAVED, scope, _NOW, later)[0] for later in (False, True))
    assert a.reports[-1].period.end == "2025-06-30" and b.reports[-1].period.end == "2025-09-30"
    assert a.facts[0].after == b.facts[0].before == 120
    stamp = a.reports[-1].accepted_at
    assert all("Tied" in _nearest(record.inventory, stamp, later)[1] for later in (False, True))
    bad = deepcopy(record.inventory)
    latest = bad["latest"]["quarterly"]
    bad["periods"]["quarterly"].append(dict(latest, form="10-Q/A", amendment=True,
                                                 accepted_at="2025-11-14T16:00:00Z"))
    assert "amended" in _nearest(bad, datetime.fromisoformat(_SAVED), True)[1]
    record = replace(record, coverage="Comparison incomplete")
    assert not evaluate(_LINK, _SAVED, scope, _NOW, True)[0]


def _panel():
    import streamlit as st
    from src.holdings_gap_evidence import render
    row, note, pairs, now = st.session_state.data
    watch = {key: (issuer, None, lambda key=key: pairs[key][1]) for key, (issuer, _) in pairs.items()}
    render(st, row, [note], watch, now, "check")


def test_owner_selects_one_side_for_a_challenge_without_sending_price_patterns_to_the_model(monkeypatch):
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda payload: calls.append(json.loads(payload)) or "A persistence")
    period = trailing_sessions(adjacent_session(datetime.fromisoformat(_SAVED).date(), -1), 12)
    stamp = close_time(datetime.fromisoformat(period[5]).date()).astimezone(_NOW.tzinfo).isoformat()
    other = replace(_LINK, ticker=OTHER.ticker, sec_cik=OTHER.sec_cik, role="Supplier.", test="Revenue falls QoQ.")
    group = Hypothesis("Infrastructure spending across holdings", "Demand drops.", (_LINK, other), stamp)
    note = Note(stamp, FICT.ticker, OTHER.ticker, period[-1], 4, 2, "b"*64, "Demand diverged.", _SAVED)
    pairs = {(p.ticker, p.sec_cik): (p, replace(_record(_history, p), coverage="Checked")) for p in (FICT, OTHER)}
    app = AppTest.from_function(_panel)
    app.session_state.data = group, note, pairs, _NOW
    app.run()
    chooser = _widget(app.selectbox, "Revisit a note against quarterly results")
    chooser.select(chooser.options[0]).run()
    rows = _table(app, "Operating evidence around the saved interpretation")
    assert [r[4] for r in rows] == ["Condition met"]*2+["Other direction"]*2
    assert len(app.get("link_button")) == 4
    ask = "Ask a question about these reported changes"
    _widget(app.checkbox, ask).check().run()
    _widget(app.text_input, "Competing explanation").input("Both businesses grew.").run()
    assert not calls
    _widget(app.button, "Ask this Mac about this evidence").click().run()
    assert not app.exception and any("Question about FICT" in t.value for t in app.text)
    payload, = calls
    assert payload["assumption"] == note.interpretation
    assert len(payload["passages"]) == 2
    assert all(p["date"] == "2025-08-01" and "$120.00" in p["text"] for p in payload["passages"])
    assert all(s not in str(payload) for s in ("SPY", "QQQ", "$130.00", "FICT", "Customer", "Supplier", note.digest))
    _widget(app.selectbox, "Inspect evidence from one side of the note").select_index(1).run()
    assert not app.exception and not any("Question about FICT" in t.value for t in app.text)
    assert not _widget(app.checkbox, ask).value
