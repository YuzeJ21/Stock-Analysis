"""Threshold checks use one explicitly selected issuer and an unchanged accounting basis."""

from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src.research_record_authoring import build_authoring_draft, preview_authoring_record
from src.research_thesis_journal import append_journal_entry, derive_journal_state
from src.sec_research_review import capture_review, save_review
from test_multi_company_sec_review import issuer_view
from test_research_record_authoring import _paths, _thesis_entry


def _receipt(value, minute, *, cik="0000001234", concept="Revenues"):
    view = issuer_view("SYN1", cik)
    view["approved_direct_fields"][0].update(value=value, concept=concept)
    view["companyfacts_identity"]["payload_sha256"] = str(minute) * 64
    return capture_review(view, profile_key="demo", saved_at=f"2026-11-02T22:0{minute}:00Z")


def _preview(paths, **changes):
    fields = dict(thesis_id="thesis-syn1", reviewer="Owner", summary="Check annual revenue.",
                  annual_metric="revenue", annual_period_end="2025-12-31", annual_test="at_least", annual_usd="100")
    draft = build_authoring_draft("assumption", profile_key="demo", ticker="SYN1", fields={**fields, **changes})
    return preview_authoring_record(draft, paths=paths, previewed_at="2026-07-22T12:30:00Z", generated_id="bound-1")


@pytest.mark.parametrize("invalid", [
    {"annual_period_end": "2025-11-31"}, {"annual_period_end": ""}, {"annual_test": "unknown"},
    {"annual_metric": ""}, {"annual_metric": "profit"}, {"annual_usd": "1e99"}, {"annual_usd": "NaN"},
    {"annual_usd": ""}, {"annual_usd": "$500"}, {"annual_usd": "100.5.0"},
])
def test_rejects_ambiguous_annual_checks(tmp_path, invalid):
    paths = _paths(tmp_path)
    append_journal_entry(paths.journal, _thesis_entry())
    assert _preview(paths, **invalid).state == "rejected"


def test_assumption_history_is_scoped_to_active_thesis_and_exact_reporting_basis(tmp_path):
    from src.thesis_annual_assumptions import annual_checks

    paths = _paths(tmp_path)
    first = _thesis_entry()
    append_journal_entry(paths.journal, first)
    bound = _preview(paths).record
    current = replace(bound, entry_id="later", recorded_at="2026-07-23T12:30:00Z")
    prior = replace(bound, source_ref=bound.source_ref.replace("100", "250"))
    state = derive_journal_state((first, prior, current), profile_key="demo", ticker="SYN1",
                                 as_of="2026-12-03T00:00:00Z")
    before = _receipt(104, 1)
    after = _receipt(92, 2)
    row, = annual_checks(state, "0000001234", before, after)
    assert row.status == "Below minimum" and row.previous == 104 and row.current == 92
    assert row.entry == current and row.retrospective
    assert annual_checks(state, "0000001239", before, after) == ()
    earlier = replace(state, as_of="2026-08-01T00:00:00Z")
    for held_state, pair in ((earlier, (before, after)), (state, (after, before)), (state, (after, after))):
        withheld, = annual_checks(held_state, "0000001234", *pair)
        assert withheld.status == "Held" and withheld.previous is withheld.current is None
    assert annual_checks(state, "0000001234", before, _receipt(92, 2, cik="0000004321")) == ()
    held, = annual_checks(state, "0000001234", before, _receipt(92, 2, concept="SalesRevenueNet"))
    assert held.status == "Held" and held.previous is held.current is None
    equal, = annual_checks(state, "0000001234", None, _receipt(100, 1))
    assert equal.status == "Within threshold" and equal.previous is None
    later = replace(first, recorded_at="2026-08-02T12:30:00Z", entry_id="revision", supersedes_entry_id=first.entry_id)
    revised = derive_journal_state((*state.entries, later), profile_key="demo", ticker="SYN1",
                                   as_of="2026-12-03T00:00:00Z")
    assert annual_checks(revised, "0000001234", before, after) == ()


def _app():
    import streamlit as st
    from src.company_research_notes import CompanyNotesScope
    from src.company_research_notes_ui import render_company_notes
    from src.sec_research_review_ui import render_company_review, render_review_monitor
    scope = CompanyNotesScope("demo", "SYN1", "0000001234")
    if st.session_state.get("monitor"):
        render_review_monitor(st, profile_key=scope.profile_key)
    else:
        render_company_notes(st, profile_key=scope.profile_key, ticker=scope.ticker, scope=scope)
        render_company_review(st, scope.ticker, {}, profile_key=scope.profile_key, expected_cik=scope.sec_cik)


def test_annual_check_from_note_preview_to_exact_pair_and_monitor(tmp_path, monkeypatch):
    from src import company_research_notes as notes, sec_research_review_ui as ui

    monkeypatch.setattr(notes, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(ui, "PROJECT_ROOT", tmp_path)
    scope = notes.CompanyNotesScope("demo", "SYN1", "0000001234")
    paths = notes.notes_paths(scope)
    append_journal_entry(paths.journal, _thesis_entry())
    pair = _receipt(104, 1), _receipt(92, 2)
    for packet in pair:
        save_review(packet, tmp_path)
    token = ".".join(packet["receipt_id"] for packet in pair)
    app = AppTest.from_function(_app)
    app.query_params.update(sec_pair=token, notes_cik=scope.sec_cik)
    app.run()
    prefix = "research-authoring:demo:SYN1:cik:0000001234:"
    fields = prefix + "field:assumption:"
    app.selectbox(key=prefix + "kind").select("assumption").run()
    assert not app.exception
    assert not any(t.key == fields + "annual_usd" for t in app.text_input)
    app.selectbox(key=fields + "annual_metric").select("revenue").run()
    app.text_area(key=fields + "summary").set_value("Check the annual revenue ceiling.")
    app.text_input(key=fields + "reviewer").set_value("Owner")
    app.text_input(key=fields + "annual_period_end").set_value("2025-12-31")
    app.text_input(key=fields + "annual_usd").set_value("90")
    app.selectbox(key=fields + "annual_test").select("at_most")
    app.button(key=prefix + "validate").click().run()
    assert not app.exception and len(notes.load_company_notes(scope).journal) == 1
    app.checkbox(key=prefix + "confirmed").check()
    app.button(key=prefix + "save").click().run()
    assert not app.exception
    assert any("Earlier 104 → selected 92 USD · Above maximum" in row.value for row in app.markdown)
    assert any("Retrospective check" in row.value for row in app.caption)
    assert any("https://www.sec.gov/Archives/" in row.value for row in app.caption)
    original = paths.journal.read_bytes()
    monitor = AppTest.from_function(_app)
    monitor.session_state["monitor"] = True
    monitor.run()
    assert not monitor.exception
    assert any("Earlier 104 → selected 92 USD · Above maximum" in row.value for row in monitor.markdown)
    assert original == paths.journal.read_bytes()
