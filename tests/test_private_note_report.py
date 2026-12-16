from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src import company_research_notes as notes
from src.private_note_report import printable_notes, search_notes
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes_ui import NOTES_APP, _entry, _scope, _snapshot


def _write(path, scope, detail):
    append_journal_entry(notes.notes_paths(scope, project_root=path).journal,
                         _entry(profile=scope.profile_key, summary=detail))


def test_private_search_matches_one_record_and_keeps_profiles_and_issuers_separate(tmp_path):
    first = _scope(profile="local")
    second = _scope(profile="local", cik="0000005566")
    other = _scope(profile="default")
    for scope, detail in ((first, "Cost of growth"), (second, "Free cash flow"), (other, "Private growth")):
        _write(tmp_path, scope, detail)
    before = _snapshot(tmp_path)
    found, gaps = search_notes("local", (first, other, second), "GrOWTH cost", project_root=tmp_path)
    assert not gaps and list(found) == [first] and found[first].detail.startswith("Cost of growth")
    assert search_notes("local", (first, other, second), "private", project_root=tmp_path) == ({}, False)
    assert _snapshot(tmp_path) == before


def test_owner_report_never_trusts_markup_or_foreign_scopes(tmp_path):
    scope = _scope(profile="local")
    _write(tmp_path, scope, '<script src="https://unsafe.invalid"></script> & text')
    loaded = notes.load_company_notes(scope, project_root=tmp_path)
    document = printable_notes(loaded, profile="local")
    assert "<script" not in document and 'default-src \'none\'' in document
    assert "&lt;script" in document and "&amp; text" in document
    assert scope.sec_cik in document and "Review due 2026-12-01" in document
    with pytest.raises(ValueError):
        printable_notes(loaded, profile="default")
    with pytest.raises(ValueError):
        printable_notes(replace(loaded, journal=(_entry(profile="default"),)), profile="local")


def test_monitor_search_opens_selected_company_and_prints_only_private_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(notes, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("NOTES_UI_ROOT", str(tmp_path))
    monkeypatch.setenv("NOTES_UI_PAGE", "monitor")
    monkeypatch.setenv("NOTES_UI_PROFILE", "local")
    first = _scope(profile="local")
    second = _scope(profile="local", cik="0000005566")
    _write(tmp_path, first, "Annual revenue")
    _write(tmp_path, second, "Operating cash flow")
    app = AppTest.from_string(NOTES_APP).run(timeout=15)
    app.text_input(key="monitor-note-search:local").set_value("cash FLOW").run()
    assert not app.exception
    assert app.selectbox(key="company-notes-monitor:local").options == ["FICT · CIK 0000005566"]
    app.button(key="company-notes-monitor-open:local").click().run()
    assert app.query_params["notes_cik"] == [second.sec_cik]
    monkeypatch.setenv("NOTES_UI_PAGE", "company")
    monkeypatch.setenv("NOTES_UI_CIK", second.sec_cik)
    app = AppTest.from_string(NOTES_APP)
    app.session_state["notebook:local:0000005566:FICT"] = True
    app.run(timeout=15)
    assert not app.exception and len(app.get("download_button")) == 1
