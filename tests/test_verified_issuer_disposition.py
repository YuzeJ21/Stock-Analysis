"""Synthetic annual receipt decisions for issuers outside the original examples."""

from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import pytest
from streamlit.testing.v1 import AppTest

from src.dashboard_navigation import canonical_workspace_query
from src.personal_research_list import add_research_issuer, check_saved_filing_inbox, load_filing_follow_ups
from src.research_workspace import research_monitor_handoff_href
from src.sec_research_review import save_review
from src.sec_review_disposition import load_disposition, resolve_pair, save_disposition
from test_multi_company_sec_review import capture
from test_personal_research_list import search_session

TICKER = "FICT"
CIK = "0000001234"
OTHER = "0000005678"


def _pair(tmp_path, cik=CIK):
    pair = tuple(capture(TICKER, cik, profile="local", when=f"2026-11-02T22:0{minute}:00Z")
                 for minute in (1, 2))
    for packet in pair:
        save_review(packet, tmp_path)
    return pair


def _ids(pair):
    return tuple(p["receipt_id"] for p in pair)


def test_generic_disposition_stays_on_exact_issuer_profile_and_pair(tmp_path):
    pair = _pair(tmp_path)
    other = _pair(tmp_path, OTHER)
    ids = _ids(pair)
    assert resolve_pair(pair, *ids, ticker=TICKER) == pair
    saved = save_disposition(tmp_path, "local", *ids, "still_open", "What changed?", ticker=TICKER)
    assert saved["sec_cik"] == CIK
    assert load_disposition(tmp_path, "local", *ids, ticker=TICKER) == saved
    assert load_disposition(tmp_path, "local", *_ids(other), ticker=TICKER) is None
    with pytest.raises(ValueError):
        load_disposition(tmp_path, "default", *ids, ticker=TICKER)
    with pytest.raises(ValueError):
        load_disposition(tmp_path, "local", ids[0], other[1]["receipt_id"], ticker=TICKER)
    with pytest.raises(ValueError):
        resolve_pair([pair[0], {**pair[1], "companyfacts_identity": {}}], *ids, ticker=TICKER)
    with pytest.raises(ValueError):
        resolve_pair(pair, *ids[::-1], ticker=TICKER)
    issuer, = add_research_issuer("local", TICKER, CIK, search_session((TICKER, CIK, False)), project_root=tmp_path)
    follow_ups = load_filing_follow_ups("local", issuer, project_root=tmp_path)
    question, = follow_ups.open_questions
    assert question.text == "What changed?"
    assert question.workbench_query["notes_cik"] == CIK
    row, = check_saved_filing_inbox("local", project_root=tmp_path)
    assert row.comparison.has_figures and row.workbench_query == question.workbench_query
    separate = load_filing_follow_ups("local", replace(issuer, sec_cik=OTHER), project_root=tmp_path)
    assert not separate.open_questions and separate.question_scope_status == "available"
    save_disposition(tmp_path, "local", *ids, "reviewed", "Checked the dates.", ticker=TICKER)
    assert not load_filing_follow_ups("local", issuer, project_root=tmp_path).open_questions


def _app():
    import streamlit as st
    from src.sec_research_review_ui import render_company_review, render_review_monitor
    if st.query_params.get("page") == "company-workbench":
        render_company_review(st, "FICT", {}, profile_key="local", expected_cik=st.query_params.get("notes_cik"))
    else:
        render_review_monitor(st, profile_key="local")


def test_monitor_reopens_bound_pair_after_new_receipt_and_blocks_wrong_cik(tmp_path, monkeypatch):
    from src import sec_research_review_ui as ui
    monkeypatch.setattr(ui, "PROJECT_ROOT", tmp_path)
    pair = _pair(tmp_path)
    ids = _ids(pair)
    token = ".".join(ids)
    at = AppTest.from_function(_app).run()
    assert not at.exception
    at.radio[0].set_value("still_open")
    at.text_area[0].set_value("Review next quarter.")
    next(b for b in at.button if b.label == "Save review status").click().run()
    assert any("Review next quarter." == item.value for item in at.text)
    at.button(key="sec-review-open-pair").click().run()
    assert not at.exception
    assert at.query_params["notes_cik"] == [CIK] and at.query_params["sec_pair"] == [token]
    notes = canonical_workspace_query("research", "Company Workbench", at.query_params)
    assert notes["sec_pair"] == token
    assert "sec_pair" not in canonical_workspace_query("research", "Company Workbench", {**notes, "notes_cik": ""})
    for raw in ("../bad", "0000000000", "１２３４５６７８９０"):
        assert "sec_pair" not in canonical_workspace_query("research", "Company Workbench", {**notes, "notes_cik": raw})
    assert any("Pinned SEC evidence comparison" in item.value for item in at.markdown)
    href = research_monitor_handoff_href(TICKER, sec_pair=token, notes_cik=CIK)
    route = canonical_workspace_query("research", "Monitor", parse_qs(urlparse(href).query))
    assert route["sec_ticker"] == TICKER and route["return_notes_cik"] == CIK
    save_review(capture(TICKER, CIK, profile="local", when="2026-11-02T22:03:00Z"), tmp_path)
    fresh = AppTest.from_function(_app)
    fresh.query_params.update(route)
    fresh.run()
    assert not fresh.exception and any("Review next quarter." == item.value for item in fresh.text)
    for bad in (OTHER, "", None):
        fresh.query_params.clear()
        fresh.query_params.update({**route, "return_notes_cik": bad} if bad is not None else
                                  {k: v for k, v in route.items() if k != "return_notes_cik"})
        fresh.run()
        assert not fresh.exception and fresh.warning
        assert not fresh.text_area
        assert not any("Review next quarter." in item.value for item in fresh.text)
