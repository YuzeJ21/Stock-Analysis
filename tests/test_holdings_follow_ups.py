"""Portfolio research counts use only held identities and no private note content."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_review import follow_up_table
from src.monitor_brief import holding_follow_ups
from src.personal_research_list import (
    CurrentReport, FilingFollowUps, FilingInboxRow, FilingUpdates, OpenFilingQuestion, SavedFilingInventory,
    TrackedIssuer, _workbench_query,
)
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_holdings_analytics import A, B, _prices, _review
from test_holdings_review_ui import _html, _open

pytest_plugins = ("test_holdings_review_ui",)

NOW = datetime(2026, 8, 18, 22, tzinfo=timezone.utc)
STAMP = "2026-08-18T21:30:00Z"


def _row(ticker, cik, **kwargs):
    issuer = TrackedIssuer(ticker, cik, ticker, "saved_research")
    baseline = SavedFilingInventory(dict(ticker=ticker, sec_cik=cik, observed_at="2026-08-01T00:00:00Z"))
    evidence = FilingInboxRow(issuer, "one_saved_filing", saved_inventory=baseline)
    return issuer, evidence, FilingFollowUps(**kwargs)


def _update(stamp=STAMP):
    return FilingUpdates(current_reports=(CurrentReport("8-K", "2026-08-17", stamp, "https://www.sec.gov/", True),))


def _summary(rows, *, checks=None, updates=None, result=None):
    if checks is None:
        checks = {key: dict(filing_status="checked", filing_success_at=STAMP) for key in (A.identity, B.identity)}
    if result is None:
        prices = {key: dict(check, last_split=None) for key, check in _prices().items()}
        result = _review(prices, positions_as_of="2026-08-17")
    return holding_follow_ups(result, rows, updates or {}, checks, now=NOW)


def test_overlapping_follow_ups_count_value_once_and_exclude_unheld_and_reassigned_names():
    query = _workbench_query(_row(*A.identity)[0], review_ids=("1" * 64, "2" * 64))
    question = OpenFilingQuestion("private question", STAMP, None, None, query)
    rows = [_row(*A.identity, journal_due="2026-08-18", open_questions=(question,)),
            _row(*B.identity, journal_due="2026-08-19"),
            _row(B.ticker, "0000009999", journal_due="2026-08-01"),
            _row("WATCH", "0000009998", note_status="unavailable")]
    summary = _summary(rows, updates={A.identity: _update()})
    assert summary["flagged"] == (("AAA",), pytest.approx(Decimal(30000) / 525))
    assert summary["total"] == 2 and summary["gaps"] == ((), 0)
    assert len(summary["categories"]) == 3
    table = follow_up_table(summary)
    assert "private question" not in table and "WATCH" not in table and "BBB" not in table
    assert table.count("57.14%") == 3


@pytest.mark.parametrize("problem", ["old", "outage", "wrong_cik", "wrong_observation", "future"])
def test_recent_checks_and_verified_submission_baselines_are_distinct(problem):
    issuer, evidence, follow = _row(*A.identity)
    stamp = STAMP
    if problem == "wrong_cik":
        evidence = replace(evidence, saved_inventory=SavedFilingInventory(dict(ticker="AAA", sec_cik=B.sec_cik)))
    if problem == "old":
        stamp = "2026-08-17T21:59:59Z"
    if problem == "future":
        stamp = "2026-08-19T21:00:00Z"
    status = "unavailable" if problem == "outage" else "checked"
    checks = {A.identity: dict(filing_status=status, filing_success_at=stamp),
              B.identity: dict(filing_status="checked", filing_success_at=STAMP)}
    update = _update("2026-08-17T20:00:00Z" if problem == "wrong_observation" else stamp)
    summary = _summary([(issuer, evidence, follow), _row(*B.identity)], checks=checks, updates={A.identity: update})
    assert bool(summary["flagged"][0]) == (problem == "old")
    assert ("Filing comparison incomplete" in summary["categories"]) == (problem == "wrong_observation")
    assert summary["incomplete_checks"] == ({A.identity} if problem == "wrong_observation" else set())
    assert ("Missing filing baseline" in summary["categories"]) == (problem == "wrong_cik")
    assert ("SEC check needed" in summary["categories"]) == (problem in ("old", "outage", "future"))


def test_incomplete_prices_leave_tasks_visible_without_partial_weights_or_historical_leak():
    rows = [_row(*A.identity, journal_due="2026-08-17"), _row(*B.identity, note_status="unavailable")]
    data = _prices()
    del data[B.identity]
    summary = _summary(rows, result=_review(data))
    assert summary["flagged"] == (("AAA",), None) and summary["gaps"] == (("BBB",), None)
    assert "%" not in follow_up_table(summary).split("<tbody>")[1]
    assert _summary(rows, result=dict(_review(_prices()), historical=True)) is None


@pytest.mark.parametrize("gap", ["split", "newer_sheet"])
def test_unverified_basket_keeps_follow_ups_but_never_assigns_weight(gap):
    rows = [_row(*A.identity, journal_due="2026-08-17"), _row(*B.identity, note_status="unavailable")]
    prices = {key: dict(check, last_split=None) for key, check in _prices().items()}
    if gap == "split":
        del prices[B.identity]["last_split"]
    result = _review(prices, positions_as_of="2026-08-19" if gap == "newer_sheet" else "2026-08-17")
    summary = _summary(rows, result=result)
    assert summary["flagged"] == (("AAA",), None) and summary["gaps"] == (("BBB",), None)
    assert all(weight is None for _, weight in summary["categories"].values())


def test_overview_shows_estimated_weight_and_opens_thesis_without_changing_any_file(tmp_path, portfolio):
    tracked, checks = portfolio
    for check in checks.values():
        check["last_split"] = None
    issuer = tracked[0]
    path = notes_paths(CompanyNotesScope("local", issuer.ticker, issuer.sec_cik), project_root=tmp_path).journal
    append_journal_entry(path, entry("local", issuer.ticker))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    app = _open(tmp_path)
    label = next(e.label for e in app.expander if e.label.startswith("Research follow-ups"))
    assert "1 of 4" in label and "8.58% of stock value (estimate)" in label and "4 with evidence gaps" in label
    assert "Thesis review due" in _html(app) and "Missing filing baseline" in _html(app)
    del checks[issuer.ticker, issuer.sec_cik]
    app.run()
    assert any("Weights require verified closes" in c.value for c in app.caption)
    app.button(key="hp-go-thesis").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Thesis"
    assert any(issuer.ticker in b.label for b in app.button)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_unverified_metadata_gap_and_new_report_can_coexist_without_double_counting():
    from src.personal_filing_check import latest_refresh_status

    row = dict(ticker=A.ticker, sec_cik=A.sec_cik, message=None, filings=[{"status": "metadata_changed"}],
               _history=[dict(price_status="unavailable", filing_status="checked", filing_success_at=STAMP)])
    state = {"personal-sec-filings:local": ((A.identity,), [row], None)}
    checks = latest_refresh_status(state, "local")
    checks[B.identity] = dict(filing_status="checked", filing_success_at=STAMP)
    summary = _summary([_row(*A.identity), _row(*B.identity)], checks=checks, updates={A.identity: _update()})
    assert summary["flagged"] == summary["gaps"] == (("AAA",), pytest.approx(Decimal(30000) / 525))
    assert set(summary["categories"]) == {"Filings since baseline", "Filing comparison incomplete"}


def test_question_for_another_issuer_is_a_gap_and_never_counts_as_open():
    query = _workbench_query(_row(*A.identity)[0], review_ids=("1" * 64, "2" * 64))
    wrong = OpenFilingQuestion("wrong", STAMP, None, None, query)
    result = _summary([_row(*A.identity), _row(*B.identity, open_questions=(wrong,))])
    assert not result["flagged"][0] and result["gaps"][0] == ("BBB",)
    assert "Open filing questions" not in result["categories"]


def test_first_quarter_is_a_gap_beside_an_amendment_then_watchlist_edit_holds_both_offline(tmp_path, monkeypatch):
    import socket
    from src.holdings_profile import Position, save_positions
    from src.personal_refresh_store import load_refresh, record_attempt, save_refresh
    from test_online_filing_context import _filing, _inventory
    from test_online_research_context_store import context, save
    from test_personal_filing_check import CLOSE_CHECK_TIME, OTHER, SCOPE, check, response
    from test_personal_refresh_store import _track

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("Unexpected network request"))
    baseline = _inventory([_filing()])
    save(context(**SCOPE, observed_at=baseline["observed_at"], filing_inventory=baseline), tmp_path, **SCOPE)
    tracked = _track(tmp_path)
    issuer, = tracked
    position = Position(issuer.ticker, issuer.sec_cik, 2, 10)
    save_positions("local", tracked, [position], as_of="2025-01-01", project_root=tmp_path)
    annual = _filing("2025-12-31", "2026-11-09", "0000001234-26-000003", "10-K/A")
    quarter = _filing("2026-09-30", "2026-11-09", "0000001234-26-000004", "10-Q")
    row, = check(tmp_path, response([annual, quarter]), issuer, observed_at=CLOSE_CHECK_TIME)
    assert [item["status"] for item in row["filings"]] == ["newer_than_saved", "baseline_missing"]
    revision, _ = load_refresh("local", tracked, project_root=tmp_path)
    record_attempt(row, {})
    save_refresh("local", tracked, [row], project_root=tmp_path, revision=revision)

    def links(app):
        return [link.proto.label for link in app.get("link_button") if link.proto.label.startswith("Open FICT 10-")]

    app = _open(tmp_path)
    assert "Filing comparison incomplete" in _html(app) and "Filings since baseline" in _html(app)
    app.button(key="hp-go-thesis").click().run()
    assert not app.exception and len(links(app)) == 1 and "10-K/A" in links(app)[0]
    assert any("Quarterly · No saved SEC submissions filing" in c.value for c in app.caption)
    assert any("Comparison incomplete · SEC checked 2026-11-10" in c.value for c in app.caption)
    _track(tmp_path, OTHER)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    app.run()
    assert not app.exception and not links(app)
    assert not any("Comparison incomplete · SEC checked" in c.value for c in app.caption)
    assert any("incomplete for FICT (2026-11-10)" in warning.value for warning in app.warning)
    reopened = _open(tmp_path)
    assert "SEC check needed" in _html(reopened) and "Filings since baseline" not in _html(reopened)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_gap_reasons_keep_distinct_periods_and_hide_duplicate_or_untrusted_detail():
    from src.personal_filing_check import filing_comparison_gaps

    row = dict(message="private payload", current_reports_withheld=2,
               filings=[dict(kind="annual", status="not_found", saved={"accession": "prior"}),
                        dict(kind="quarterly", status="not_found", saved=None)],
               current_reports=[dict(status="absent_from_saved")] * 2 + [dict(status="previously_saved")])
    reasons = filing_comparison_gaps(row)
    assert len(reasons) == 4 and "private payload" not in str(reasons)
    assert reasons[1].startswith("Annual ·") and "Quarterly" not in str(reasons)
    assert reasons[-1] == "Current reports · Absent from saved observation"


@pytest.mark.parametrize("minute, expected", [(29, "Filings since baseline"), (30, "Filings since baseline"),
                                               (31, "Check predates saved evidence")])
def test_saved_observation_can_overtake_a_cached_check_on_the_same_day(minute, expected):
    from types import SimpleNamespace
    from src.holdings_review_ui import _show_filing_comparison

    issuer, evidence, follow = _row(*A.identity)
    evidence.saved_inventory.inventory["observed_at"] = f"2026-08-18T21:{minute}:00Z"
    summary = _summary([(issuer, evidence, follow), _row(*B.identity)], updates={A.identity: _update()})
    assert list(summary["categories"]) == [expected]
    if minute > 30:
        assert not summary["flagged"][0] and summary["gaps"][0] == ("AAA",)
        messages = []
        _show_filing_comparison(SimpleNamespace(caption=messages.append), issuer, evidence,
                                dict(status="checked", observed_at=STAMP), _update(), now=NOW)
        assert len(messages) == 1 and "21:30 UTC predates saved evidence" in messages[0]
        assert "21:31 UTC" in messages[0]
