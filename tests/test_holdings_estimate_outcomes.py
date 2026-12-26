"""Owner feedback on synthetic linked quarterly estimates through the private portfolio view."""
from dataclasses import replace
from datetime import date, timedelta
import json

import pytest

from src import holdings_expectations as estimates
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_profile import load_position_profile
from src.research_outcome_review import load_outcomes
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_post_earnings import _after_close, _render, review as review
from test_holdings_review_ui import _NOW, _open
from test_online_filing_context import _filing
from test_online_research_tools import reseal_inventory

pytest_plugins = ("test_holdings_review_ui",)


@pytest.fixture
def linked(tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    paths = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path)
    original = replace(entry("local"), recorded_at="2025-06-01T00:00:00Z", effective_at="2025-06-01T00:00:00Z",
                       summary="Renewals protect profit.")
    append_journal_entry(paths.journal, original)
    ref, _ = estimates._current_thesis(tmp_path, KEY, BEFORE)
    ids = tuple((i.ticker, i.sec_cik) for i in tracked)
    with monkeypatch.context() as clock:
        clock.setattr(estimates, "_now", lambda: BEFORE)
        for basis, target in (("NetIncomeLoss", "10"), ("Revenues", "140")):
            estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], KEY, ENTRY.start, ENTRY.end,
                            basis, target, reason="Customers renew.", thesis_ref=ref)
    append_journal_entry(paths.journal, replace(original, entry_id="later", supersedes_entry_id=original.entry_id,
                                               recorded_at="2025-10-01T15:00:00Z", summary="A newer thesis."))
    old = review[1][KEY]
    stamp = (_NOW - timedelta(hours=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
    checks[KEY]["filing_success_at"] = stamp
    return paths


def _control(group, label):
    return next(w for w in group if w.label == label)


def _preview(app, measure):
    _control(app.checkbox, f"Assess my {measure} assumption").check()
    _render(app)
    _control(app.radio, "How did the evidence affect this assumption?").set_value("Mixed")
    _control(app.text_input, "Reviewer").set_value("Fixture owner")
    _control(app.text_area, "What did you learn from this result?").set_value("The renewal rate held up.")
    _control(app.text_area, "What will you test next time?").set_value("Separate pricing from retention.")
    _control(app.button, "Preview assessment").click()
    _render(app)
    assert not _control(app.checkbox, "I reviewed this assessment and its filing").value


def _confirm(app):
    _control(app.checkbox, "I reviewed this assessment and its filing").check()
    _control(app.button, "Save assessment in Notes").click()
    _render(app)


def test_next_estimate_recalls_only_the_confirmed_comparable_lesson(tmp_path, portfolio, linked, review, monkeypatch):
    from src.holdings_estimate_outcomes import _previous_lesson

    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    _confirm(app)
    saved = linked.outcomes.read_bytes()
    records = estimates.expectations(tmp_path)

    def prepare(start, end):
        _control(app.date_input, "Quarter starts").set_value(start)
        _control(app.date_input, "Quarter ends").set_value(end)
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    def lesson():
        return " ".join(t.value for t in app.text if "Next test" in t.value)

    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()
    assert not app.exception and not lesson()
    prepare(date(2026, 10, 1), date(2026, 12, 31))
    assert not lesson()
    start, end = date(2027, 1, 1), date(2027, 3, 31)
    prepare(start, end)
    assert "Separate pricing from retention." in lesson() and "Customers renew." in lesson()
    assert "Mixed" in lesson() and "USD +3" in lesson()
    assert "A newer thesis." not in lesson()
    assert not _control(app.text_input, "What has to be true for this estimate? (optional)").value
    _control(app.text_input, "My expectation in full USD").set_value("31")
    _control(app.selectbox, "US GAAP figure").select("Revenues")
    prepare(start, end)
    assert not lesson() and not _control(app.text_input, "My expectation in full USD").value
    _control(app.selectbox, "US GAAP figure").select("NetIncomeLoss")
    prepare(start, end)
    assert lesson()
    draft = dict(root=tmp_path, cutoff=_NOW, start=start, basis=ENTRY.basis)
    assert not _previous_lesson(replace(FICT, sec_cik="0000005678"), records[0],
                                review[0][KEY], review[1][KEY], **draft)
    assert not _previous_lesson(FICT, records[0], review[0][KEY], None, **draft)
    assert not _previous_lesson(FICT, records[0], review[0][KEY], review[1][KEY],
                                **dict(draft, cutoff=_NOW - timedelta(minutes=1)))
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    prepare(start, end)
    assert not lesson()
    portfolio[1][KEY]["filing_comparison_incomplete"] = False

    def amended(facts, filings):
        _after_close(facts, filings)
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    review[1][KEY] = _context(amended)["filing_inventory"]
    prepare(start, end)
    assert not lesson()
    assert linked.outcomes.read_bytes() == saved and estimates.expectations(tmp_path) == records


def test_lesson_at_lock_requires_explicit_input_and_exact_review_before_the_save(
        tmp_path, portfolio, linked, review, monkeypatch):
    from src.holdings_estimate_outcomes import _assessment_id, lesson_reference
    from src.holding_disclosures import original_period_filing
    from decimal import Decimal

    clock = [_NOW]
    monkeypatch.setattr(estimates, "_now", lambda: clock[0])
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    _confirm(app)
    original = linked.outcomes.read_bytes()
    lesson, = load_outcomes(linked.outcomes)
    ref = lesson_reference(lesson)
    assert ref != lesson_reference(replace(lesson, learning="Something else."))
    records, revision = estimates.expectations(tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in portfolio[0])
    old = estimates._packet(records)
    anchor = original_period_filing(review[1][KEY], records[0].end)
    first_id = _assessment_id(estimates.MatchedEstimate(records[0], Decimal(13)), anchor)
    start, end = date(2027, 1, 1), date(2027, 3, 31)

    def save(**overrides):
        values = dict(lesson_ref=ref, lesson_change="Split pricing and renewals.", before_lesson_usd="12",
                      snapshot=review[0][KEY], inventory=review[1][KEY])
        estimates._save(tmp_path, ids, revision, KEY, str(start), str(end), ENTRY.basis, "15", **(values | overrides))

    with pytest.raises(ValueError):
        save()
    clock[0] += timedelta(seconds=1)
    for damage in (dict(lesson_ref="a" * 64), dict(lesson_change=""), dict(lesson_ref=""),
                   dict(inventory=None), dict(snapshot=None), dict(before_lesson_usd="NaN")):
        with pytest.raises(ValueError):
            save(**damage)
    assert estimates.expectations(tmp_path) == (records, revision)

    def edit():
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    app.radio(key="hp-section").set_value("Financials")
    edit()
    _control(app.date_input, "Quarter starts").set_value(start)
    _control(app.date_input, "Quarter ends").set_value(end)
    edit()
    note = "I separated pricing from renewals. <b>Decision</b>"
    change = "How did the earlier lesson change my reasoning? (optional)"
    initial = "My estimate before this change in full USD (optional)"
    assert not _control(app.text_input, change).value
    _control(app.text_input, "My expectation in full USD").set_value("15")
    _control(app.text_input, initial).set_value("12")
    _control(app.button, "Save my expectation").click()
    edit()
    assert any("Describe how" in w.value for w in app.warning)
    _control(app.text_input, change).set_value(note)
    _control(app.button, "Preview before locking").click()
    edit()
    assert estimates.expectations(tmp_path) == (records, revision)
    assert any("USD 12" in t.value and "USD 15" in t.value for t in app.text)
    # A stale submit cannot silently discard a requested link or transfer it to a replacement.
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    _control(app.button, "Save my expectation").click()
    edit()
    assert estimates.expectations(tmp_path) == (records, revision)
    assert any("Nothing was saved" in w.value for w in app.warning)
    assert _control(app.text_input, "My expectation in full USD").value == "15"
    portfolio[1][KEY]["filing_comparison_incomplete"] = False
    edit()
    assert not _control(app.text_input, change).value and not _control(app.text_input, initial).value
    _control(app.text_input, change).set_value(note)
    _control(app.text_input, initial).set_value("12")
    _control(app.button, "Save my expectation").click()
    edit()
    locked, _ = estimates.expectations(tmp_path)
    assert locked[:-1] == records and locked[-1].lesson_ref == ref
    assert locked[-1].before_lesson_usd == "12" and locked[-1].lesson_change == note
    assert not locked[-1].thesis_ref
    assert estimates._packet(locked)["schema"] == "holding-expectations-v4"
    assert estimates._packet(locked)["entries"][:-1] == old["entries"]
    assert _assessment_id(estimates.MatchedEstimate(locked[0], Decimal(13)), anchor) == first_id
    edit()
    assert any(note in t.value for t in app.text)
    assert not any(note in m.value for m in app.markdown)
    assert linked.outcomes.read_bytes() == original


def test_legacy_lessons_keep_point_errors_and_never_supply_missing_forecast_bounds():
    from decimal import Decimal

    from src.holdings_earnings_challenge import _lesson_comparison

    old = estimates.MatchedEstimate(ENTRY, Decimal("8"))
    current = estimates.MatchedEstimate(replace(ENTRY, low_usd="-2", high_usd="11"), Decimal("-2.25"))
    headers, rows, note = _lesson_comparison(old, current)
    assert len(headers) == 8 and rows[0][-3:] == ("—", "—", "—")
    assert rows[1][-3:] == ("−$2.00 to $11.00", "$13.00", "−$0.25") and not note
    same_width = estimates.MatchedEstimate(current.entry, Decimal("11"))
    _, rows, note = _lesson_comparison(current, same_width)
    assert rows[1][-1] == "Inside" and not note
    headers, rows, note = _lesson_comparison(old, old)
    assert len(headers) == len(rows[0]) == 5 and not note


def test_challenge_rechecks_prior_lesson_with_current_filings_but_excludes_hindsight(
        tmp_path, portfolio, review, monkeypatch):
    from src.holding_disclosures import original_period_filing
    from src.holdings_estimate_outcomes import _assessment_id
    from src.research_outcome_review import SCHEMA_VERSION, ResearchOutcome, append_reviewed_outcome

    paths = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path)
    decision = replace(entry("local"), recorded_at="2024-06-01T00:00:00Z", effective_at="2024-06-01T00:00:00Z")
    append_journal_entry(paths.journal, decision)
    ref, _ = estimates._current_thesis(tmp_path, KEY, BEFORE)
    ids = tuple((i.ticker, i.sec_cik) for i in portfolio[0])
    for year, basis, value in ((2024, "NetIncomeLoss", "13"), (2024, "Revenues", "90"),
                               (2025, "NetIncomeLoss", "10"), (2025, "Revenues", "121")):
        with monkeypatch.context() as clock:
            clock.setattr(estimates, "_now", lambda: BEFORE.replace(year=year))
            bounds = dict(low_usd="12" if year == 2024 else "6", high_usd="14") if basis == "NetIncomeLoss" else {}
            estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], KEY, f"{year}-07-01", f"{year}-09-30",
                            basis, value, reason=f"Customer retention in {year}.", thesis_ref=ref, **bounds)
    snapshot = review[0][KEY]

    def refresh(old):
        stamp = (_NOW - timedelta(hours=1)).isoformat()
        review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
        portfolio[1][KEY]["filing_success_at"] = stamp

    refresh(review[1][KEY])
    prior_end = "2024-09-30"
    anchor = original_period_filing(review[1][KEY], prior_end)
    prior, _ = estimates._direct_quarter(FICT, snapshot, review[1][KEY], _NOW, prior_end)
    locked = estimates.expectations(tmp_path)
    for row in locked[0][:2]:
        income = row.basis == "NetIncomeLoss"
        when = BEFORE + timedelta(seconds=-1 if income else 1)
        figure = estimates.MatchedEstimate(row, prior.figures[row.basis])
        record = ResearchOutcome(SCHEMA_VERSION, _assessment_id(figure, anchor), "local", row.ticker,
                                 decision.thesis_id, decision.entry_id, when.isoformat(), row.saved_at,
                                 anchor["accepted_at"], "Fixture owner", "mixed", "Earlier assessment.", "SEC 10-Q",
                                 f"{anchor['source_url']} · {row.basis} · {row.end}", anchor["accepted_at"],
                                 "Check gross retention." if income else "Later hindsight about pricing.")
        append_reviewed_outcome(paths.outcomes, record, confirm_reviewed=True)
    saved = paths.outcomes.read_bytes()
    app = _open(tmp_path)

    def challenge():
        _render(app)
        next(c for c in app.checkbox if c.label.startswith("Challenge my estimates")).check()
        _render(app)
        return [h.proto.body for h in app.get("html") if "Forecast gaps before and after" in h.proto.body]

    table, = challenge()
    assert all(t in table for t in ("2024-09-30", "2025-09-30", "+$4.00", "+$3.00"))
    assert all(t in table for t in ("$12.00 to $14.00", "$6.00 to $14.00", "$2.00", "$8.00", "Inside"))
    assert table.count("+$3.00") == 2
    assert any("inside a wider range" in c.value for c in app.caption)
    assert any("Check gross retention." in t.value for t in app.text)
    assert not any("Later hindsight" in t.value for t in app.text)
    assert any("Both estimates were below" in c.value for c in app.caption)
    assert any("Use of this lesson was not recorded" in c.value for c in app.caption)
    assert any("000000123424000003/report.htm" in b.proto.url and "Lesson source" in b.label
               for b in app.get("link_button"))

    from src import holdings_intelligence
    from src.holdings_estimate_outcomes import lesson_reference

    reviewed, _ = load_outcomes(paths.outcomes)
    updated = list(locked[0])
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *_: updated)
    original_entry = updated[2]
    updated[2] = replace(original_entry, lesson_change="I separated paid renewals from promotions.",
                         before_lesson_usd="18", lesson_ref=lesson_reference(reviewed))

    def same_quarter():
        challenge()
        return "".join(h.proto.body for h in app.get("html") if "Same-quarter forecast revision" in h.proto.body)

    revised = same_quarter()
    assert all(s in revised for s in ("$18.00", "$10.00", "$13.00", "$5.00", "$3.00", "2025-09-30"))
    assert any("reduced absolute error by $2.00" in c.value for c in app.caption)
    assert any("I separated paid renewals" in t.value for t in app.text)
    updated[2] = replace(updated[2], before_lesson_usd="12.50")
    assert "$12.50" in same_quarter()
    assert any("increased absolute error by $2.50" in c.value for c in app.caption)
    updated[2] = replace(updated[2], before_lesson_usd="16")
    assert same_quarter() and any("absolute error was unchanged" in c.value for c in app.caption)
    updated[2] = replace(updated[2], before_lesson_usd="")
    assert not same_quarter() and any("no earlier amount" in c.value for c in app.caption)
    updated[2] = replace(updated[2], before_lesson_usd="18", lesson_ref="a" * 64)
    assert not same_quarter()
    assert any("Cannot verify the lesson" in c.value for c in app.caption)
    assert not any("Check gross retention" in t.value for t in app.text)
    updated[2] = replace(updated[2], lesson_ref=lesson_reference(reviewed))

    from test_holdings_estimate_accuracy import _summary
    from test_holdings_expectations import _open as open_history

    def history():
        with monkeypatch.context() as records:
            records.setattr(estimates, "expectations", lambda root: (updated, locked[1]))
            records.setattr(estimates, "_now", lambda: _NOW)
            panel = open_history(tmp_path, _NOW.date(), {KEY: snapshot})
            panel.session_state["inventories"] = review[1]
            panel.checkbox(key="hp-estimate-revisions").check().run()
            assert not panel.exception
            return _summary(panel, "Forecast revisions after lessons")

    assert history() == [["FICT", "Net income", "Before", "1 of 1", "0", "0", "$5.00", "$3.00", "+$2.00", "1 / 0 / 0"]]

    def amended(facts, filings):
        _after_close(facts, filings)
        filings.append(_filing(prior_end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    refresh(_context(amended)["filing_inventory"])
    assert history() == [["FICT", "Net income", "Before", "0 of 1", "0", "1", *(["—"] * 4)]]
    assert not challenge()
    assert not any("Same-quarter forecast revision" in h.proto.body for h in app.get("html"))
    assert not any("inside a wider range" in c.value for c in app.caption)
    assert not any("Check gross retention." in t.value for t in app.text)
    assert paths.outcomes.read_bytes() == saved and estimates.expectations(tmp_path) == locked


def test_separate_confirmed_assessments_share_a_filing_and_keep_the_original_thesis(tmp_path, portfolio, linked):
    journal = linked.journal.read_bytes()
    locked = estimates.expectations(tmp_path)
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    app = _open(tmp_path)
    _render(app)
    def progress():
        return next(c.value for c in app.caption if "assessments confirmed" in c.value)

    assert "0 of 2 eligible assessments confirmed · 2 open" in progress()
    _preview(app, "Net income")
    assert not linked.outcomes.exists()
    assert "0 of 2 eligible assessments confirmed" in progress()
    _confirm(app)
    assert "1 of 2 eligible assessments confirmed · 1 open" in progress()
    first, = load_outcomes(linked.outcomes)
    assert first.original_thesis_entry_id == "entry-one" and first.outcome_state == "mixed"
    assert first.observation_start == BEFORE.isoformat() and first.observation_end == first.source_published_at
    assert first.source_published_at.startswith("2025-11-03T22:11:00")
    assert first.learning == "Separate pricing from retention." and "NetIncomeLoss" in first.source_ref
    assert "000000123425000003/report.htm" in first.source_ref
    assert "10" in first.summary and "13" in first.summary and "The renewal rate held up." in first.summary
    app = _open(tmp_path)
    _render(app)
    assert any(first.learning in t.value for t in app.text)
    assert not any(w.label == "Assess my Net income assumption" for w in app.checkbox)
    _preview(app, "Revenue")
    _confirm(app)
    assert "2 of 2 eligible assessments confirmed · 0 open" in progress()
    earlier, later = load_outcomes(linked.outcomes)
    assert earlier == first and "Revenues" in later.source_ref
    assert later.outcome_id != first.outcome_id and first.observation_start == later.observation_start
    assert linked.journal.read_bytes() == journal and estimates.expectations(tmp_path) == locked
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == profile


def test_revised_result_cannot_reopen_a_previously_assessed_estimate(tmp_path, portfolio, linked, review):
    from src.online_research_context_store import _snapshot

    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    _confirm(app)
    saved = linked.outcomes.read_bytes()

    def corrected(facts, filings):
        _after_close(facts, filings)
        facts["NetIncomeLoss"]["units"]["USD"][2]["val"] = 14

    review[0][KEY] = _snapshot(_context(corrected))
    _render(app)
    assert not any(c.label == "Assess my Net income assumption" for c in app.checkbox)
    assert any(c.label == "Assess my Revenue assumption" for c in app.checkbox)
    assert not any("Separate pricing from retention." in t.value for t in app.text)
    body = next(h.proto.body for h in app.get("html") if 'aria-label="Results vs my estimates"' in h.proto.body)
    assert "Check Notes" in body and "$14.00" in body
    assert any("0 of 1 eligible assessments confirmed · 1 open · 1 to verify" in c.value for c in app.caption)
    assert linked.outcomes.read_bytes() == saved


@pytest.mark.parametrize("same_issuer", [True, False])
def test_estimate_locked_after_preview_cannot_inherit_an_unconfirmed_lesson(
        tmp_path, portfolio, linked, monkeypatch, same_issuer):
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    ids = tuple((i.ticker, i.sec_cik) for i in portfolio[0])
    key = KEY if same_issuer else next(k for k in ids if k != KEY)
    locked_at = _NOW + timedelta(seconds=1)
    monkeypatch.setattr(estimates, "_now", lambda: locked_at)
    estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], key,
                    "2027-01-01", "2027-03-31", "NetIncomeLoss", "17")
    locked = estimates.expectations(tmp_path)
    later = locked_at + timedelta(seconds=1)
    monkeypatch.setattr("test_holdings_review_ui._NOW", later)
    _confirm(app)
    if same_issuer:
        assert not linked.outcomes.exists()
        assert any("Preview again" in w.value for w in app.warning)
        _control(app.button, "Preview assessment").click()
        _render(app)
        _confirm(app)
    saved, = load_outcomes(linked.outcomes)
    assert saved.reviewed_at == (later if same_issuer else _NOW).isoformat()
    assert estimates.expectations(tmp_path) == locked


def test_changed_draft_and_unmatched_filing_check_cannot_save_a_preview(tmp_path, portfolio, linked):
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    _control(app.text_area, "What will you test next time?").set_value("Changed after preview.")
    _confirm(app)
    assert not linked.outcomes.exists()
    assert not any(w.label == "Save assessment in Notes" for w in app.button)
    _control(app.button, "Preview assessment").click()
    _render(app)
    portfolio[1][KEY]["filing_success_at"] = _NOW.isoformat()
    _confirm(app)
    assert not linked.outcomes.exists()
    assert not any(w.label.startswith("Assess my") for w in app.checkbox)


def test_assessment_rechecks_the_displayed_packet_and_removal_of_a_linked_revision(tmp_path, portfolio,
                                                                                   linked, review):
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Revenue")
    assert _control(app.button, "Save assessment in Notes").disabled
    old = review[1][KEY]
    stamp = (_NOW - timedelta(minutes=20)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
    portfolio[1][KEY]["filing_success_at"] = stamp
    _confirm(app)
    assert not linked.outcomes.exists()
    assert not any(w.label == "Save assessment in Notes" for w in app.button)
    _preview(app, "Revenue")
    linked.journal.unlink()
    _confirm(app)
    assert not linked.outcomes.exists()
    assert any("Linked thesis unavailable" in text.value for text in app.text)
    assert not any(w.label.startswith("Assess my") for w in app.checkbox)
