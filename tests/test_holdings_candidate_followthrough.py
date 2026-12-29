"""No early lead survives a later reversal, reporting gap or changed accounting basis."""
from dataclasses import replace
import json
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local
from src.holdings_candidate_followthrough import subsequent
from src.holdings_candidate_history import series
from src.holdings_candidate_outcomes import annual, compare
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import _record, _NOW, FICT, KEY, OTHER
from test_online_filing_context import _filing

_CANDIDATE = OTHER.ticker, OTHER.sec_cik


def _reported(facts, filings, values):
    for name in ("Revenues", "OperatingIncomeLoss"):
        rows = facts[name]["units"]["USD"]
        for row in rows:
            if row["fy"] == 2025 and row["form"] == "10-Q" and name == "Revenues":
                row["val"] = {"2025-03-31": 30, "2025-06-30": 30, "2025-09-30": 40}[row["end"]]
                if row["start"] == "2025-01-01":
                    row["val"] = {"2025-03-31": 30, "2025-06-30": 60, "2025-09-30": 100}[row["end"]]
            if row["end"] == "2025-12-31" and name == "Revenues" and values[0] == 40:
                row["val"] = 180
    for i, value in enumerate(values):
        filed = ("2026-05-01", "2026-08-03")[i]
        accession = f"0000001234-26-00000{i+2}"
        end = ("2026-03-31", "2026-06-30")[i]
        for name, amount in (("Revenues", value), ("OperatingIncomeLoss", 10+i)):
            rows = facts[name]["units"]["USD"]
            rows.append(dict(rows[i], start=f"2026-0{1+3*i}-01", end=end, accn=accession, filed=filed, fy=2026, val=amount))
        filings.append(_filing(end, filed, accession, "10-Q"))


def _inputs():
    records, reports = {}, {}
    for issuer, values in ((OTHER, (40, 35)), (FICT, (33, 39))):
        record = replace(_record(lambda f, r: _reported(f, r, values), issuer), coverage="Checked")
        check = dict(filing_status="checked", filing_success_at=record.inventory["observed_at"])
        key = issuer.ticker, issuer.sec_cik
        records[key] = record
        reports[key] = annual(issuer, record, check, _NOW, {}, "test")
    held = reports[KEY]
    outcome = SimpleNamespace(progress=held.sales, growth=(.288,), windows=held.windows,
                              current=records[KEY].inventory["latest"]["annual"])
    return records, reports[_CANDIDATE], outcome


def test_shorter_history_changed_basis_late_annual_and_missing_first_quarter_all_stop_follow_up():
    records, candidate, item = _inputs()
    a, b = (series(k, records[k], _NOW) for k in (_CANDIDATE, KEY))
    assert subsequent(a, b, candidate, item) == ((a[1], b[1]), (a[0], b[0]))
    assert not subsequent(a, b[1:], candidate, item)
    assert not subsequent(a[:1], b[:1], candidate, item)
    assert not subsequent((replace(a[0], definition="Other"), a[1]), b, candidate, item)
    item.current = dict(item.current, accepted_at=a[1].accepted)
    assert not subsequent(a, b, candidate, item)


def _panel():
    import streamlit as st
    from src.holdings_candidate_followthrough import render

    render(st, **st.session_state.data)


def test_a_reversed_lead_and_question_disappear_while_waiting_for_the_other_company(monkeypatch):
    records, candidate, item = _inputs()
    pair = _CANDIDATE, KEY
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: calls.append(json.loads(packet)) or "B mix")
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = dict(records=records, valid=[pair], results={pair: compare(candidate, item)},
                                  candidates={_CANDIDATE: candidate}, outcomes={KEY: item}, now=_NOW, token="test")
    app.run()
    title = "What happened after the annual comparison?"
    assert _table(app, title)[0][2:6] == ["+25.00 pp", "2", "2026-06-30", "−13.33 pp"]
    assert _table(app, title)[0][-1] == "Lead reversed"
    assert [r[-1] for r in _table(app, "How the business comparison changed")] == ["Candidate", "Holding"]
    assert len(app.get("link_button")) == 8
    _widget(app.checkbox, "Test two explanations for this growth comparison").check().run()
    _widget(app.text_input, "Why the growth gap changed").input("Customer mix changed.")
    _widget(app.text_input, "Competing explanation").input("Timing shifted.").run()
    assert not calls
    _widget(app.button, "Ask this Mac which quarter to question").click().run()
    assert [r["date"] for r in calls[0]["passages"]] == ["2026-05-01", "2026-08-03"]
    assert all(word not in str(calls[0]) for word in ("FICT", "MOCK", "28.80", "sec.gov"))
    assert any("Question about the quarter ended 2026-06-30" in t.value for t in app.text)
    records[KEY] = _record(lambda f, r: _reported(f, r, (33,)))
    app.run()
    assert _table(app, title)[0][-1] == "No matched follow-up"
    assert not app.get("link_button") and not app.text_input and len(calls) == 1
