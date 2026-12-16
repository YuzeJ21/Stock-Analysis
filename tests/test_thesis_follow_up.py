"""Owner judgments stay separate from source evidence and preserve append-only history."""

from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src.research_record_authoring import build_authoring_draft, preview_authoring_record, confirm_authoring_preview
from src.research_thesis_journal import append_journal_entry, derive_journal_state, load_journal_entries
from test_research_record_authoring import _paths, _thesis_entry


def _preview(paths, *, kind="review", **changes):
    fields = dict(thesis_id="thesis-syn1", reviewer="Owner", review_disposition="supported",
                  summary="The original evidence supports the hypothesis.", review_due_date="2026-10-01",
                  source="Filed annual report", source_ref="https://example.invalid/report")
    fields.update(changes)
    draft = build_authoring_draft(kind, profile_key="demo", ticker="SYN1", fields=fields)
    return draft, preview_authoring_record(draft, paths=paths, previewed_at="2026-09-02T12:00:00Z", generated_id="answer")


def _state(paths):
    return derive_journal_state(load_journal_entries(paths.journal), profile_key="demo", ticker="SYN1",
                                as_of="2026-09-03T00:00:00Z")


@pytest.mark.parametrize(("choice", "label"), [
    ("supported", "Supported"), ("challenged", "Challenged"),
    ("requires_review", "Requires review"), ("insufficient_evidence", "Insufficient evidence"),
])
def test_preview_confirmation_reopens_active_decision_until_revision(tmp_path, choice, label):
    paths = _paths(tmp_path)
    first = _thesis_entry()
    append_journal_entry(paths.journal, first)
    assert _state(paths).overdue
    draft, preview = _preview(paths, review_disposition=choice)
    assert preview.state == "reviewable"
    assert not _state(paths).latest_thesis_review
    kwargs = dict(paths=paths, current_draft=draft, active_profile_key="demo", active_ticker="SYN1", active_kind="review")
    assert not confirm_authoring_preview(preview, **kwargs, confirm_reviewed=False).write_performed
    assert confirm_authoring_preview(preview, **kwargs, confirm_reviewed=True).write_performed
    assert not confirm_authoring_preview(preview, **kwargs, confirm_reviewed=True).write_performed
    state = _state(paths)
    assert state.thesis_disposition == label and state.current_thesis == first
    assert state.latest_thesis_review == preview.record
    assert not state.overdue and state.review_due_date == "2026-10-01"
    assert not state.supporting_evidence and not state.conflicting_evidence
    revision = replace(first, entry_id="later", recorded_at="2026-09-02T13:00:00Z",
                       supersedes_entry_id=first.entry_id, review_due_date="2026-11-01")
    append_journal_entry(paths.journal, revision)
    changed = _state(paths)
    assert not changed.latest_thesis_review and not changed.thesis_disposition
    assert changed.entries == (first, preview.record, revision)


def test_owner_review_requires_active_thesis_reason_and_appropriate_source(tmp_path):
    paths = _paths(tmp_path)
    assert _preview(paths)[1].state == "rejected"
    append_journal_entry(paths.journal, _thesis_entry())
    for fields in ({"review_disposition": ""}, {"review_disposition": "invalid"}, {"source_ref": ""},
                   {"thesis_id": "other"}, {"summary": ""}, {"review_due_date": "2026-15-28"}):
        assert _preview(paths, **fields)[1].state == "rejected"
    _, deferred = _preview(paths, review_disposition="insufficient_evidence", source="", source_ref="",
                           summary="No new filing was available.")
    assert deferred.state == "reviewable"
    assert len(load_journal_entries(paths.journal)) == 1


@pytest.mark.parametrize("kind", ["counter_thesis", "assumption", "risk", "invalidation"])
def test_thesis_context_supports_reviewed_conditions_without_rewriting_the_thesis(tmp_path, kind):
    paths = _paths(tmp_path)
    append_journal_entry(paths.journal, _thesis_entry())
    draft, preview = _preview(paths, kind=kind, source_published_at="2026-07-20T10:00:00Z",
                              review_due_date="", review_disposition="")
    assert preview.state == "reviewable"
    assert confirm_authoring_preview(preview, paths=paths, current_draft=draft, active_profile_key="demo",
                                     active_ticker="SYN1", active_kind=kind, confirm_reviewed=True).write_performed
    state = _state(paths)
    assert state.current_thesis == _thesis_entry()
    assert state.entries[-1].entry_type == kind and state.entries[-1].source_ref == "https://example.invalid/report"


def test_owner_can_cite_the_pinned_pair_reopen_after_reload_and_see_its_loss(tmp_path, monkeypatch):
    from src import company_research_notes as notes, sec_research_review_ui as ui
    from src.sec_research_review import save_review
    from test_company_research_notes_ui import NOTES_APP, _entry, _scope
    from test_multi_company_sec_review import capture

    monkeypatch.setattr(notes, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(ui, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("NOTES_UI_ROOT", str(tmp_path))
    monkeypatch.setenv("NOTES_UI_PROFILE", "demo")
    paths = notes.notes_paths(_scope())
    append_journal_entry(paths.journal, _entry())
    pair = [capture("FICT", "0000001234", profile="demo", when=f"2026-11-02T22:0{minute}:00Z")
            for minute in (1, 2)]
    saved = [save_review(packet, tmp_path) for packet in pair]
    original = [path.read_bytes() for path in saved]
    token = ".".join(packet["receipt_id"] for packet in pair)
    app = AppTest.from_string(NOTES_APP)
    app.query_params.update(sec_pair=token, notes_cik="0000001234")
    app.run()
    prefix = "research-authoring:demo:FICT:cik:0000001234:"
    app.selectbox(key=prefix + "kind").select("review").run()
    assert not app.exception
    app.checkbox(key=prefix + "cite:" + token).check().run()
    fields = prefix + "field:review:"
    app.selectbox(key=fields + "review_disposition").select("challenged")
    app.text_area(key=fields + "summary").set_value("Review the operating assumptions.")
    app.text_input(key=fields + "reviewer").set_value("Owner")
    app.text_input(key=fields + "review_due_date").set_value("2030-08-01")
    app.button(key=prefix + "validate").click().run()
    assert not app.exception and len(load_journal_entries(paths.journal)) == 1
    app.checkbox(key=prefix + "confirmed").check()
    app.button(key=prefix + "save").click().run()
    assert not app.exception
    _, row = load_journal_entries(paths.journal)
    assert row.evidence_direction == "challenged" and row.review_due_date == "2030-08-01"
    assert row.source_ref == "sec-pair:" + token
    assert [path.read_bytes() for path in saved] == original
    reopened = AppTest.from_string(NOTES_APP).run()
    assert any("Your assessment · Challenged" in c.value for c in reopened.caption)
    reopened.button(key="journal-citation:" + row.entry_id).click().run()
    assert reopened.query_params["sec_pair"] == [token]
    assert reopened.query_params["notes_cik"] == ["0000001234"]
    saved[0].unlink()
    reopened.run()
    assert any("could not be verified" in c.value for c in reopened.caption)
    assert not any(b.key == "journal-citation:" + row.entry_id for b in reopened.button)


def test_open_review_and_later_conflicting_evidence_remain_actionable(tmp_path):
    from src.personal_research_list import FilingFollowUps, TrackedIssuer, filing_review_item

    paths = _paths(tmp_path)
    issuer = TrackedIssuer("SYN1", "0000001234", "Example", "sec_directory")
    append_journal_entry(paths.journal, _thesis_entry())
    draft, preview = _preview(paths, review_disposition="requires_review", review_due_date="")
    assert confirm_authoring_preview(preview, paths=paths, current_draft=draft, active_profile_key="demo",
                                     active_ticker="SYN1", active_kind="review", confirm_reviewed=True).write_performed
    state = _state(paths)
    assert state.review_due_date == ""
    item = filing_review_item(issuer, None, FilingFollowUps(journal=state))
    assert item.journal_query["notes_cik"] == issuer.sec_cik and "Requires review" in item.journal_reason

    resolved = replace(preview.record, entry_id="conclusion", evidence_direction="supported",
                       recorded_at="2026-09-02T14:00:00Z", review_due_date="2026-11-01")
    append_journal_entry(paths.journal, resolved)
    assert filing_review_item(issuer, None, FilingFollowUps(journal=_state(paths))) is None
    conflicting = replace(resolved, entry_id="contradiction", entry_type="evidence", evidence_direction="conflicting",
                          recorded_at="2026-09-02T15:00:00Z", source_published_at="2026-09-02T14:30:00Z",
                          review_due_date="")
    append_journal_entry(paths.journal, conflicting)
    state = _state(paths)
    assert state.thesis_disposition == "Supported" and state.latest_thesis_review == resolved
    assert "Conflicting evidence" in filing_review_item(issuer, None, FilingFollowUps(journal=state)).journal_reason


@pytest.mark.parametrize("deferred", ["requires_review", "insufficient_evidence"])
def test_deferred_review_does_not_complete_the_conflict_check(deferred):
    from src.decision_process_scorecard import build_decision_process_scorecard
    from test_decision_process_scorecard import _complete_state, _report

    state = _complete_state()
    latest = replace(state.entries[-1], evidence_direction=deferred)
    state = replace(state, entries=(*state.entries[:-1], latest))
    scorecard = build_decision_process_scorecard(_report(), profile_key="demo", journal_state=state, review_items=())
    check = next(row for row in scorecard.checks if row.key == "conflicting_evidence_reviewed")
    assert check.state == "action_needed"
