"""Scheduled reviews use the issuer's journal dates, without inferring activity."""

from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src import company_research_notes as notes
from src.research_thesis_journal import (
    ReviewSchedule, append_journal_entry, derive_journal_state, review_schedule,
)
from test_company_research_notes_ui import NOTES_APP, _entry, _scope, _visible


def _review(day, decision="supported", next_due=""):
    return replace(
        _entry(), entry_id=f"assessment-{day}", entry_type="review",
        recorded_at=f"2026-12-{day:02}T12:00:00Z", evidence_direction=decision,
        source="Annual filing", source_ref="https://example.invalid/report",
        review_due_date=next_due,
    )


def _schedule(*rows, as_of="2026-12-15T00:00:00Z"):
    state = derive_journal_state(rows, profile_key="demo", ticker="FICT", as_of=as_of)
    return review_schedule(state)


def test_count_only_reached_deadlines_and_explicit_assessments():
    history = (
        _entry(),
        _review(1, "challenged", "2026-12-04"),
        _review(6, "supported", "2026-12-09"),
        _review(9, "requires_review", "2026-12-11"),
        _review(12, "insufficient_evidence", "2026-12-15"),
        _review(15, "supported", "2026-12-22"),
    )
    result = _schedule(*history)
    assert result == ReviewSchedule(completed=2, late=1, deferred=2, open=1)
    assert result.due == 5
    assert _schedule(*history, as_of="2026-12-15T12:00:00Z") == ReviewSchedule(
        completed=3, late=1, deferred=2, upcoming=1,
    )


def test_no_cross_scope_or_free_text_completion_and_no_unscheduled_credit():
    assert _schedule(_entry(), replace(_review(1), profile_key="other"),
                     replace(_review(2), ticker="OTHER"), replace(_review(3), thesis_id="other"),
                     _review(4, "context")) == ReviewSchedule(open=1)
    assert _schedule(replace(_entry(), review_due_date=""), _review(1)) == ReviewSchedule()
    assert _schedule(_entry(), _review(1, "requires_review"), _review(2)) == ReviewSchedule(deferred=1)


def test_reschedules_preserve_missed_deadlines_and_deduplicate_repeated_dates():
    def revision(previous, at, due):
        return replace(_entry(), entry_id=at, supersedes_entry_id=previous.entry_id,
                       recorded_at=at + "T08:00:00Z", review_due_date=due)

    first = _entry()
    changed = revision(first, "2026-11-20", "2026-12-03")
    repeated = revision(changed, "2026-12-04", "2026-12-03")
    moved = revision(repeated, "2026-12-05", "2026-12-08")
    assert _schedule(first, changed, repeated, moved, _review(8)) == ReviewSchedule(
        completed=1, replaced=1,
    )
    assert _schedule(first, changed, repeated, _review(5)) == ReviewSchedule(completed=1, late=1)
    assert _schedule(first, changed, _review(1, next_due="2026-12-31")) == ReviewSchedule(upcoming=1)


@pytest.mark.parametrize("date", ["2026-11-06", "2026-11-07"])
def test_no_credit_for_reminders_created_on_or_after_the_date(date):
    assert _schedule(replace(_entry(), review_due_date=date), _review(1)) == ReviewSchedule()


def test_use_utc_record_date_and_withhold_ambiguous_order():
    row = replace(_review(1), recorded_at="2026-12-01T23:30:00-05:00")
    assert _schedule(_entry(), row, as_of="2026-12-02T00:00:00Z") == ReviewSchedule(open=1)
    assert _schedule(_entry(), row) == ReviewSchedule(completed=1, late=1)
    same = replace(_review(2), recorded_at="2026-12-02T04:30:00Z")
    assert _schedule(_entry(), row, same) is None


def test_company_notes_show_recorded_deadlines_without_writes(tmp_path, monkeypatch):
    from src import company_research_notes_ui as ui

    monkeypatch.setattr(notes, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("NOTES_UI_PROFILE", "demo")
    monkeypatch.setattr(ui, "_note_state", lambda journal, profile, ticker: derive_journal_state(
        journal, profile_key=profile, ticker=ticker, as_of="2026-12-15T00:00:00Z",
    ))
    path = notes.notes_paths(_scope()).journal
    append_journal_entry(path, _entry())
    append_journal_entry(path, _review(2, next_due="2027-01-01"))
    before = path.read_bytes()
    app = AppTest.from_string(NOTES_APP).run(timeout=20)
    assert not app.exception
    visible = _visible(app)
    assert "1 of 1 due completed" in visible and "1 late" in visible and "1 upcoming" in visible
    assert "preview" in visible and "Review scheduled for 2026-12-01" in visible
    assert path.read_bytes() == before
    monkeypatch.setenv("NOTES_UI_CIK", "0000004321")
    app.run()
    assert not app.exception and "due completed" not in _visible(app)
