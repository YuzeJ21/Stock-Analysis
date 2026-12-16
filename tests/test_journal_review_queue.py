"""Journal deadlines remain actionable even when the issuer has no saved SEC filing."""

from dataclasses import replace
from datetime import datetime, timezone, timedelta

import pytest

from src import personal_research_list as research_list
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_personal_research_list import add_reviewed


def _scheduled_review(tmp_path, due):
    issuer, = add_reviewed(tmp_path, "AMD")
    scope = CompanyNotesScope("local", issuer.ticker, issuer.sec_cik)
    journal = notes_paths(scope, project_root=tmp_path).journal
    append_journal_entry(journal, replace(entry("local", issuer.ticker), review_due_date=due))
    return issuer


@pytest.mark.parametrize("days", [-1, 0, 1])
def test_journal_deadline_enters_queue_without_a_filing(tmp_path, days):
    due = (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()
    issuer = _scheduled_review(tmp_path, due)
    evidence, = research_list.check_saved_filing_inbox("local", project_root=tmp_path)
    assert evidence.status == "no_saved_filing"
    follow_ups = research_list.load_filing_follow_ups("local", issuer, project_root=tmp_path)
    assert follow_ups.journal.current_thesis.summary == entry("local", issuer.ticker).summary
    item = research_list.filing_review_item(issuer, evidence, follow_ups)
    if days > 0:
        assert item is None
        return
    assert item is not None
    assert item.new_filing is None and item.workbench_query is None and not item.open_question_count
    assert item.journal_due == due and item.journal_overdue is (days < 0)
    assert item.journal_query == dict(mode="research", page="company-workbench", ticker=issuer.ticker,
                                      section="notes", notes_cik=issuer.sec_cik)
    for other in (replace(issuer, sec_cik="0000009876"), replace(issuer, ticker="OTHER")):
        separate = research_list.load_filing_follow_ups("local", other, project_root=tmp_path)
        assert research_list.filing_review_item(other, None, separate) is None
    separate = research_list.load_filing_follow_ups("default", issuer, project_root=tmp_path)
    assert research_list.filing_review_item(issuer, None, separate) is None
