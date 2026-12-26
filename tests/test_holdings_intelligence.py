"""A refreshed baseline or read flag cannot supersede an owner's dated thesis review."""
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_intelligence import review_signals
from src.personal_research_list import FilingFollowUps
from src.research_thesis_journal import derive_journal_state
from test_company_research_notes import entry
from test_holdings_fundamentals import FICT, OTHER
from test_online_filing_context import NOW, _filing, _inventory
from test_personal_filing_check import _current_filing

pytest_plugins = ("test_holdings_review_ui",)

THESIS = replace(entry("local"), recorded_at="2026-02-01T12:00:00Z", effective_at="2026-02-01T12:00:00Z")
REVIEW = replace(THESIS, entry_id="review", entry_type="review", evidence_direction="supported",
                 recorded_at="2026-03-01T07:00:00-05:00")
CHALLENGE = replace(THESIS, entry_id="challenge", entry_type="evidence", evidence_direction="conflicting",
                    recorded_at="2026-03-01T12:01:00Z", summary="Customer retention slipped.")


def _follow(*notes):
    journal = derive_journal_state(notes, profile_key="local", ticker="FICT", as_of=NOW.isoformat())
    return FilingFollowUps(note_status="available", journal=journal, journal_due=journal.review_due_date)


def _signals(*notes, inventory=None):
    return review_signals(FICT, _follow(*notes), inventory, now=NOW)


def test_cutoff_is_last_owner_review_including_time_zone_and_exact_acceptance():
    inventory = _inventory([_filing(), _current_filing(10, "2026-03-03", items="2.02"),
                            _current_filing(11, "2026-03-04", items="9.01")])
    before = _signals(THESIS, inventory=inventory)
    assert {d["form"] for d in before.documents} == {"10-K", "8-K"}
    after = _signals(THESIS, REVIEW, inventory=inventory)
    assert [d["form"] for d in after.documents] == ["8-K"]
    assert after.decision == "Supported" and after.baseline.isoformat() == "2026-03-01T12:00:00+00:00"
    assert after.reasons == ["1 filing since review"]


def test_only_new_counterevidence_prompts_and_current_revision_conditions_display():
    condition = replace(THESIS, entry_id="risk", entry_type="invalidation", recorded_at="2026-02-05T12:00:00Z")
    initial = _signals(THESIS, condition, REVIEW, CHALLENGE)
    assert initial.reasons == ["New conflicting evidence"] and initial.condition == condition.summary
    assert initial.challenge == CHALLENGE.summary
    reviewed = replace(REVIEW, entry_id="review2", recorded_at="2026-03-03T00:00:00Z")
    assert not _signals(THESIS, condition, REVIEW, CHALLENGE, reviewed).reasons
    revision = replace(THESIS, supersedes_entry_id=THESIS.entry_id, entry_id="revision",
                       recorded_at="2026-03-05T00:00:00Z", summary="Updated thesis")
    later = _signals(THESIS, REVIEW, CHALLENGE, condition, revision)
    assert not (later.reasons or later.condition or later.challenge or later.decision)
    assert later.thesis == "Updated thesis"


def test_missing_or_untrusted_data_never_becomes_an_all_clear_or_an_invented_thesis():
    assert _signals(inventory=_inventory()).gap == "Write a thesis to start comparing evidence."
    assert not _signals(THESIS).documents and "filing" in _signals(THESIS).gap
    assert not _signals(THESIS, inventory=dict(_inventory(), ticker="OTHER")).documents
    assert not review_signals(OTHER, _follow(THESIS), _inventory(), now=NOW).thesis
    assert not _signals(replace(THESIS, recorded_at="2026-12-01T00:00:00Z")).thesis
    future = replace(CHALLENGE, recorded_at="2026-11-09T00:00:00Z")
    assert not _signals(THESIS, future).challenge
    unavailable = replace(_follow(THESIS), note_status="unavailable")
    signal = review_signals(FICT, unavailable, _inventory(), now=NOW)
    assert not signal.thesis and "journal" in signal.gap


def test_amendment_open_question_and_due_review_do_not_change_disposition():
    amendment = _filing(filed="2026-03-20", accession="0000001234-26-000003", form="10-K/A")
    decision = replace(REVIEW, evidence_direction="requires_review", review_due_date="2026-10-01")
    item = _signals(THESIS, decision, inventory=_inventory([_filing(), amendment]))
    assert item.documents[0]["amendment"] and item.documents[0]["source_url"].endswith("/report.htm")
    assert item.reasons == ["Review due", "1 filing since review"]
    assert item.decision == "Requires review"


def _monitor_with_review():
    import streamlit as st
    from test_holdings_review_ui import _monitor
    st.session_state["test_open"] = True
    st.session_state["hp-intelligence"] = True
    _monitor()


def test_overview_explains_one_prompted_holding_and_preserves_private_records(tmp_path, portfolio):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from src.holdings_profile import load_position_profile

    tracked, checks = portfolio
    for check in checks.values():
        check["last_split"] = None
    before = load_position_profile("local", tracked, project_root=tmp_path)
    scope = CompanyNotesScope("local", FICT.ticker, FICT.sec_cik)
    journal = notes_paths(scope, project_root=tmp_path).journal
    append_journal_entry(journal, THESIS)
    append_journal_entry(journal, replace(CHALLENGE, source="Issuer", source_ref="Annual report",
                                           source_published_at=THESIS.recorded_at))
    saved = journal.read_bytes()
    app = AppTest.from_function(_monitor_with_review, default_timeout=15)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception
    title = next(e.label for e in app.expander if e.label.startswith("Portfolio intelligence"))
    assert "1 of 4" in title and "8.58% of stock value (estimate)" in title
    assert any(CHALLENGE.summary in t.value for t in app.text)
    assert sum("Write a thesis" in t.value for t in app.caption) == 3
    assert app.button(key="hp-intel-notes-" + FICT.sec_cik).label == "Review FICT in Notes"
    checks[tracked[-1].ticker, tracked[-1].sec_cik].pop("last_split")
    app.run()
    title = next(e.label for e in app.expander if e.label.startswith("Portfolio intelligence"))
    assert not app.exception and "1 of 4" in title and "of stock value" not in title
    assert any(CHALLENGE.summary in t.value for t in app.text)
    assert journal.read_bytes() == saved
    assert load_position_profile("local", tracked, project_root=tmp_path) == before


def test_kpi_prompt_works_before_first_thesis_without_inventing_an_owner_decision(tmp_path, portfolio, monkeypatch):
    from src import holdings_kpi_review, holdings_review_ui
    from src.online_research_context_store import _snapshot
    from test_holdings_fundamentals import KEY, _context

    ids = tuple((i.ticker, i.sec_cik) for i in portfolio[0])
    holdings_kpi_review._save(tmp_path, ids, {KEY: "revenue"}, None, rules={KEY: ("Quarter above", "120")})
    saved = {KEY: _snapshot(_context())}
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: (saved, {}, set()))
    app = AppTest.from_function(_monitor_with_review, default_timeout=15)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception
    assert any("FICT" in m.value and "KPI threshold met" in m.value for m in app.markdown)
    assert any("130" in t.value and "120" in t.value for t in app.text)
    assert any("Only the latest period met" in t.value for t in app.text)
    assert any(b.proto.label == "Prior KPI period · 2025-06-30" and "000000123425000002" in b.proto.url
               for b in app.get("link_button"))
    assert sum("Write a thesis" in c.value for c in app.caption) == 4
    assert any(b.proto.label == "Open KPI filing" for b in app.get("link_button"))
    saved.clear()
    app.run()
    assert not app.exception and not any("KPI threshold met" in m.value for m in app.markdown)
    assert any("Check KPI evidence" in c.value for c in app.caption)
    assert not any("Prior KPI period" in b.proto.label for b in app.get("link_button"))


@pytest.mark.parametrize("issue", ["last verified only", "failed", "comparison incomplete"])
def test_a_failed_check_withholds_a_kpi_hit_until_the_same_issuer_recovers(tmp_path, portfolio, monkeypatch, issue):
    from src import holdings_kpi_review, holdings_review_ui
    from src.online_research_context_store import _snapshot
    from test_holdings_fundamentals import KEY, _context

    tracked, checks = portfolio
    ids = tuple((i.ticker, i.sec_cik) for i in tracked)
    holdings_kpi_review._save(tmp_path, ids, {KEY: "revenue"}, None, rules={KEY: ("Quarter above", "120")})
    settings = holdings_kpi_review.preferences(tmp_path)
    saved = {KEY: _snapshot(_context())}
    prior = set()
    if issue == "last verified only":
        prior.add(KEY)
    elif issue == "failed":
        checks[KEY]["filing_status"] = "unavailable"
    else:
        checks[KEY]["filing_comparison_incomplete"] = True
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: (saved, {}, set()))
    monkeypatch.setattr(holdings_review_ui, "_apply_prior_filing_checks",
                        lambda state, issuers, inventories, now: ({KEY: saved[KEY]["context"]["filing_inventory"]}, prior))
    app = AppTest.from_function(_monitor_with_review, default_timeout=15)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception and not any("KPI threshold met" in m.value for m in app.markdown)
    assert any("Refresh filings before checking the KPI" in t.value for t in app.text)
    assert not any(b.proto.label == "Open KPI filing" for b in app.get("link_button"))
    checks[KEY].update(filing_status="checked", filing_comparison_incomplete=False)
    prior.clear()
    app.run()
    assert not app.exception and any("KPI threshold met" in m.value for m in app.markdown)
    assert holdings_kpi_review.preferences(tmp_path) == settings


def test_two_locked_estimates_prompt_once_then_clear_after_review_without_rewriting_history(
        tmp_path, portfolio, monkeypatch):
    from src import holdings_expectations as estimates
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.holdings_profile import load_position_profile
    from src.online_research_context_store import save_research_context
    from src.research_thesis_journal import append_journal_entry
    from test_holdings_expectations import BEFORE, ENTRY
    from test_holdings_fundamentals import KEY, _context

    tracked, _ = portfolio
    before = load_position_profile("local", tracked, project_root=tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in tracked)
    with monkeypatch.context() as clock:
        clock.setattr(estimates, "_now", lambda: BEFORE)
        for basis, amount in (("NetIncomeLoss", "10"), ("Revenues", "125")):
            estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], KEY, ENTRY.start, ENTRY.end,
                            basis, amount)
    saved = estimates.expectations(tmp_path)
    save_research_context(_context(), profile_key="local", ticker=FICT.ticker, sec_cik=FICT.sec_cik,
                          project_root=tmp_path)
    app = AppTest.from_function(_monitor_with_review, default_timeout=20)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    assert not app.exception
    assert any("Portfolio intelligence · 1 of 4" in e.label for e in app.expander)
    assert any("FICT" in m.value and "Results vs my estimates" in m.value for m in app.markdown)
    assert any("Saved comparison only" in c.value for c in app.caption)
    assert any("Net income" in t.value and "Difference +3 (+30.00%)" in t.value for t in app.text)
    assert any("Revenue" in t.value and "Difference +5 (+4.00%)" in t.value for t in app.text)
    assert sum("Open results for 2025-09-30" in b.proto.label for b in app.get("link_button")) == 1
    assert sum("Write a thesis" in c.value for c in app.caption) == 4

    # A review recorded after the 10-Q but before the saved observation covers this report.
    journal = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    append_journal_entry(journal, THESIS)
    append_journal_entry(journal, replace(REVIEW, source="Issuer", source_ref="Quarterly report",
                                          source_published_at="2025-11-01T12:00:00Z"))
    app.run()
    assert not app.exception
    assert not any("Results vs my estimates" in m.value for m in app.markdown)
    assert not any("Difference +3" in t.value for t in app.text)
    assert estimates.expectations(tmp_path) == saved
    assert load_position_profile("local", tracked, project_root=tmp_path) == before


def test_estimate_moves_use_the_matching_10q_acceptance_and_hold_each_missing_window_independently(
        tmp_path, portfolio, monkeypatch):
    from src import holdings_expectations as estimates, holdings_review_ui
    from src.online_research_context_store import _snapshot
    from test_holdings_expectations import BEFORE, ENTRY
    from test_holdings_fundamentals import KEY, _context

    def after_close(facts, filings):
        for field in facts.values():
            for rows in field.get("units", {}).values():
                for row in rows:
                    if row["accn"] == "0000001234-25-000003":
                        row["filed"] = "2025-11-03"
        for row in filings:
            if row["accessionNumber"] == "0000001234-25-000003":
                row.update(filingDate="2025-11-03", acceptanceDateTime="2025-11-03T22:11:00Z")

    tracked, checks = portfolio
    ids = tuple((issuer.ticker, issuer.sec_cik) for issuer in tracked)
    with monkeypatch.context() as clock:
        clock.setattr(estimates, "_now", lambda: BEFORE)
        estimates._save(tmp_path, ids, None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, ENTRY.usd)
    original = estimates.expectations(tmp_path)
    saved = {KEY: _snapshot(_context(after_close))}
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: (saved, {}, set()))
    days = [f"2025-11-{i:02}" for i in (3, 4, 5, 6, 7, 10)]
    checks[KEY]["last_split"] = None
    bars = list(zip(days, [100, 110, 108, 109, 112, 115], strict=True))
    checks[KEY]["closes"] = bars + checks[KEY]["closes"]
    funds = {"SPY": [(d, 100 + i) for i, d in enumerate(days)], "QQQ": [(d, 100) for d in days[:2]]}
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (funds, ()))
    app = AppTest.from_function(_monitor_with_review, default_timeout=20)
    app.session_state["test_root"] = str(tmp_path)

    def render():
        app.run()
        assert not app.exception
        return next((n.proto.body for n in app.get("html") if 'aria-label="FICT · 10-Q price moves"' in n.proto.body), "")

    table = render()
    assert any("Difference +3 (+30.00%)" in t.value for t in app.text)
    assert any("2025-11-03" in c.value and "17:11:00 ET" in c.value and "After close" in c.value for c in app.caption)
    assert all(part in table for part in ("2025-11-03", "2025-11-04", "2025-11-10", "+10.00%", "+15.00%", "+9.00 pp"))
    assert table.count("+10.00 pp") == 2 and "—" in table
    checks[KEY]["closes"].pop(2)
    short = render()
    assert "+10.00%" in short and "+15.00%" not in short and any("5 sessions" in c.value for c in app.caption)
    checks[KEY]["price_status"] = "stale"
    assert not render() and any("Difference +3" in t.value for t in app.text)
    checks[KEY].update(price_status="checked", filing_status="unavailable")
    assert not render() and not any("Difference +3" in t.value for t in app.text)
    assert estimates.expectations(tmp_path) == original


def test_review_opens_only_the_requested_company_and_quarter_and_cannot_follow_a_sold_name(
        tmp_path, portfolio, monkeypatch):
    from src import holdings_expectations as estimates
    from src.holdings_profile import load_position_profile, save_positions
    from test_holdings_expectations import BEFORE, ENTRY

    tracked, _ = portfolio
    before = load_position_profile("local", tracked, project_root=tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in tracked)
    with monkeypatch.context() as clock:
        clock.setattr(estimates, "_now", lambda: BEFORE)
        for key, start, end, value in (
            (ids[0], ENTRY.start, ENTRY.end, "111"),
            (ids[1], ENTRY.start, ENTRY.end, "222"),
            (ids[1], "2026-01-01", "2026-03-31", "333"),
        ):
            estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], key, start, end, "Revenues", value)
    saved = estimates.expectations(tmp_path)
    app = AppTest.from_function(_monitor_with_review, default_timeout=20)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    action = "hp-intel-estimates-" + ids[1][1]
    app.button(key=action).click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Financials"
    assert app.selectbox(key="hp-expectation-issuer").value == ids[1]
    text = " ".join(m.value for m in app.markdown)
    assert "MOCK · Revenue · USD 333" in text and "USD 222" not in text and "USD 111" not in text
    assert any("No matching direct 10-Q" in m.value for m in app.markdown)
    next(s for s in app.selectbox if s.label == "Saved expectations").select("All held quarters").run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert all("USD " + amount in text for amount in ("111", "222", "333"))
    assert estimates.expectations(tmp_path) == saved
    assert load_position_profile("local", tracked, project_root=tmp_path) == before
    app.radio(key="hp-section").set_value("Overview").run()
    save_positions("local", tracked, before.positions[:1] + before.positions[2:], as_of="2026-12-14",
                   project_root=tmp_path, revision=before.revision)
    app.button(key=action).click().run()
    assert not app.exception and any("no longer held" in w.value for w in app.warning)
    assert not any("USD 333" in m.value or "USD 222" in m.value for m in app.markdown)
    assert estimates.expectations(tmp_path) == saved


def test_threshold_from_financials_follows_held_issuers_but_never_edits_a_position(tmp_path, portfolio):
    from src.holdings_kpi_review import preferences
    from src.holdings_profile import load_position_profile, save_positions
    from src.online_research_context_store import save_research_context
    from test_holdings_fundamentals import KEY, _context
    from test_holdings_review_ui import _section

    tracked, _ = portfolio
    before = load_position_profile("local", tracked, project_root=tmp_path)
    save_research_context(_context(), profile_key="local", ticker=FICT.ticker, sec_cik=FICT.sec_cik,
                          project_root=tmp_path)

    def reopen():
        app = AppTest.from_function(_monitor_with_review, default_timeout=20)
        app.session_state["test_root"] = str(tmp_path)
        app.run()
        assert not app.exception
        return app

    app = reopen()
    _section(app, "Financials")
    next(x for x in app.selectbox if x.label == "FICT metric").select("Diluted EPS")
    next(b for b in app.button if b.label == "Save KPI choices").click().run()
    assert not app.exception
    next(x for x in app.selectbox if x.label == "FICT review when").select("Quarter below")
    next(x for x in app.text_input if x.label.startswith("FICT threshold")).input("1.00")
    next(b for b in app.button if b.label == "Save review thresholds").click().run()
    assert not app.exception and preferences(tmp_path)[1] == {KEY: ("Quarter below", "1.00")}
    _section(app, "Overview")
    assert any("KPI threshold met" in m.value for m in app.markdown)
    assert any("0.89 USD per share" in t.value for t in app.text)
    assert load_position_profile("local", tracked, project_root=tmp_path) == before
    saved = preferences(tmp_path)
    # Keep the issuer on the watchlist but remove it from the synthetic position sheet.
    save_positions("local", tracked, before.positions[1:], as_of="2026-12-14",
                   project_root=tmp_path, revision=before.revision)
    updated = reopen()
    assert any("Portfolio intelligence · 0 of 3" in e.label for e in updated.expander)
    assert not any("KPI threshold met" in m.value for m in updated.markdown)
    assert any("set a review threshold" in c.value for c in updated.caption)
    assert preferences(tmp_path) == saved
