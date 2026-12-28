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
    return _store_linked(tmp_path, portfolio, review, monkeypatch)


def _store_linked(tmp_path, portfolio, review, monkeypatch, *, older=False, revenue=None, **income):
    tracked, checks = portfolio
    paths = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path)
    original = replace(entry("local"), recorded_at="2025-06-01T00:00:00Z", effective_at="2025-06-01T00:00:00Z",
                       summary="Renewals protect profit.")
    append_journal_entry(paths.journal, original)
    ref, _ = estimates._current_thesis(tmp_path, KEY, BEFORE)
    ids = tuple((i.ticker, i.sec_cik) for i in tracked)
    with monkeypatch.context() as clock:
        if older:
            clock.setattr(estimates, "_now", lambda: BEFORE - timedelta(days=10))
            estimates._save(tmp_path, ids, None, KEY, "2025-04-01", "2025-06-30", "NetIncomeLoss", "8",
                            reason="Early renewals cover fixed costs.", thesis_ref=ref)
        clock.setattr(estimates, "_now", lambda: BEFORE)
        for basis, target in (("NetIncomeLoss", "10"), ("Revenues", "140")):
            estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], KEY, ENTRY.start, ENTRY.end,
                            basis, target, reason="Customers renew.", thesis_ref=ref,
                            **(income if basis == ENTRY.basis else revenue or {}))
    append_journal_entry(paths.journal, replace(original, entry_id="later", supersedes_entry_id=original.entry_id,
                                               recorded_at="2025-10-01T15:00:00Z", summary="A newer thesis."))
    old = review[1][KEY]
    stamp = (_NOW - timedelta(hours=1)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(old).replace(old["observed_at"], stamp)))
    checks[KEY]["filing_success_at"] = stamp
    return paths


def _control(group, label):
    return next(w for w in group if w.label == label)


def _preview(app, measure, judgment="Mixed"):
    _control(app.checkbox, f"Assess my {measure} assumption").check()
    _render(app)
    _control(app.radio, "How did the evidence affect this assumption?").set_value(judgment)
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


def test_split_assessments_require_the_same_checked_quarter_and_original_thesis_revision():
    from types import SimpleNamespace
    from src.holdings_estimate_outcomes import _split_assessments

    sales = replace(ENTRY, basis="Revenues", reason="Renewals grew.", thesis_ref="a" * 64)
    income = replace(ENTRY, reason="Renewals covered higher costs.", thesis_ref=sales.thesis_ref)

    def compare(other=income, *, state="Confirmed", judgment="not_supported", accession="original"):
        records = {sales: ("Confirmed", SimpleNamespace(outcome_state="supported")),
                   other: (state, SimpleNamespace(outcome_state=judgment))}
        matched = {sales: (None, {"accession": "original"}, None), other: (None, {"accession": accession}, None)}
        return _split_assessments(records, matched)

    assert compare() == [("FICT · 2025-09-30", "Revenue", "Net income")]
    assert not compare(replace(income, ticker="MOCK", sec_cik="0000006789"))
    assert not compare(replace(income, start="2025-07-02"))
    assert not compare(replace(income, thesis_ref="b" * 64))
    assert not compare(replace(income, thesis_ref=""))
    assert not compare(accession="revised")
    assert not compare(state="Check Notes")
    assert not compare(judgment="mixed") and not compare(judgment="inconclusive")


def test_all_closed_forecasts_separate_range_accuracy_from_my_thesis_judgment(
        tmp_path, portfolio, review, monkeypatch):
    from src.holdings_profile import save_positions
    from src.online_research_context_store import _snapshot

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in tracked)
    monkeypatch.setattr(estimates, "_now", lambda: BEFORE - timedelta(days=30))
    estimates._save(tmp_path, ids, None, KEY, "2025-04-01", "2025-06-30", "NetIncomeLoss", "-2")
    paths = _store_linked(tmp_path, portfolio, review, monkeypatch, low_usd="9", high_usd="13",
                          revenue=dict(low_usd="139", high_usd="141"))
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    estimates._save(tmp_path, ids, estimates.expectations(tmp_path)[1], KEY, "2027-01-01", "2027-03-31",
                    "Revenues", "160")
    original = estimates.expectations(tmp_path)
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income", "Not supported")
    _confirm(app)
    _preview(app, "Revenue", "Supported")
    _confirm(app)
    outcome = paths.outcomes.read_bytes()
    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()

    def table():
        assert not app.exception
        return "".join(w.proto.body for w in app.get("html") if "Forecast results and thesis reviews" in w.proto.body)

    assert not table()
    assert any("2 of 3 closed forecasts reviewed" in c.value and "1 without a thesis link" in c.value
               for c in app.caption)
    app.checkbox(key="hp-estimate-review-detail").check().run()
    body = table()
    assert "2027-03-31" not in body and "2025-06-30" in body
    assert all(text in body for text in ("No thesis link", "+$2.00", "Below", "Revenue"))
    assert any(all(t in row for t in ("Net income", "+$3.00", "Inside", "Not supported", "Confirmed"))
               for row in body.split("</tr>"))
    assert any("1 of 1" in c.value and "inside" in c.value and "Not supported" in c.value for c in app.caption)
    assert any("1 of 1" in c.value and "outside" in c.value and "Supported" in c.value for c in app.caption)
    label = "Revisit both assessments · FICT · 2025-09-30"
    assert any("Supported · Revenue" in c.value and "Not supported · Net income" in c.value for c in app.caption)
    _control(app.button, label).click().run()
    assert not app.exception and _control(app.selectbox, "Saved expectations").value == "FICT · 2025-09-30"
    assert all(any(f"My assessment · {state}" in t.value for t in app.text)
               for state in ("Supported", "Not supported"))
    assert paths.outcomes.read_bytes() == outcome
    _control(app.selectbox, "Saved expectations").select("All held quarters").run()
    app.checkbox(key="hp-estimate-review-detail").check().run()
    assert _control(app.button, label)

    def corrected(facts, filings):
        _after_close(facts, filings)
        facts["NetIncomeLoss"]["units"]["USD"][2]["val"] = 14

    review[0][KEY] = _snapshot(_context(corrected))
    app.run()
    assert "Check Notes" in table() and "+$4.00" in table() and "Above" in table()
    assert not any(b.label == label for b in app.button)
    assert not any("Supported · Revenue" in c.value for c in app.caption)
    assert "Not supported" not in table() and not any("1 of 1" in c.value and "inside" in c.value for c in app.caption)
    checks[KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert "Check 10-Q" in table() and "No thesis link" in table()
    assert "+$4.00" not in table() and "Confirmed" not in table()
    assert paths.outcomes.read_bytes() == outcome and estimates.expectations(tmp_path) == original


def test_grouped_results_count_contrasting_judgments_once_and_drop_corrected_evidence(
        tmp_path, portfolio, review, monkeypatch):
    from src.holdings_profile import save_positions
    from src.online_research_context_store import _snapshot
    from test_holdings_estimate_exposure import _rows

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    paths = _store_linked(tmp_path, portfolio, review, monkeypatch, low_usd="9", high_usd="13",
                          revenue=dict(low_usd="139", high_usd="141"))
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    original = estimates.expectations(tmp_path)
    app = _open(tmp_path)
    _render(app)
    app.checkbox(key="hp-forecast-exposure").check()

    def contrasts():
        _render(app)
        return _rows(app, "Forecast results and contrasting assessments")

    assert not contrasts()
    _preview(app, "Net income", "Not supported")
    assert not contrasts()
    _confirm(app)
    assert len(contrasts()) == 1
    _preview(app, "Revenue", "Supported")
    _confirm(app)
    saved = paths.outcomes.read_bytes()
    assert [r[2:5] for r in contrasts()] == [
        ["Net income", "Above estimate", "Not supported"], ["Revenue", "Below estimate", "Supported"]]
    assert any("2 figures across 1 holding · 8.58% of all stock value" in c.value for c in app.caption)
    app.checkbox(key="hp-forecast-ranges").check()
    assert [r[3] for r in contrasts()] == ["Within range", "Below range"]
    select = "Read the assumption and next test"
    _control(app.selectbox, select).select_index(0)
    assert contrasts()
    assert any("Customers renew." in t.value and "Separate pricing from retention." in t.value for t in app.text)
    assert any(b.label.startswith("Assessment filing") and "000000123425000003" in b.proto.url
               for b in app.get("link_button"))
    app.checkbox(key="hp-post-business-first").check()
    assert contrasts() and not any("8.58%" in c.value for c in app.caption)

    def correction(facts, filings):
        _after_close(facts, filings)
        facts["NetIncomeLoss"]["units"]["USD"][2]["val"] = 14

    review[0][KEY] = _snapshot(_context(correction))
    remaining, = contrasts()
    assert remaining[2] == "Revenue" and _control(app.selectbox, select).value is None
    assert not any(b.label.startswith("Assessment filing") for b in app.get("link_button"))
    checks[KEY]["filing_comparison_incomplete"] = True
    assert not contrasts() and not any(w.label == select for w in app.selectbox)
    assert paths.outcomes.read_bytes() == saved and estimates.expectations(tmp_path) == original


def test_finish_an_overlooked_quarter_from_history_without_replacing_the_latest_assessment(
        tmp_path, portfolio, review, monkeypatch):
    from src.holdings_profile import save_positions

    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    paths = _store_linked(tmp_path, portfolio, review, monkeypatch, older=True)
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    original = estimates.expectations(tmp_path)
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    _confirm(app)
    latest, = load_outcomes(paths.outcomes)
    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()
    assert not app.exception

    def progress():
        return next(c.value for c in app.caption if "closed forecasts with a thesis" in c.value)

    assert "1 reviewed · 2 open · 0 held" in progress()
    _control(app.button, "Review oldest open forecast · FICT · 2025-06-30").click().run()
    assert not app.exception and _control(app.selectbox, "Saved expectations").value == "FICT · 2025-06-30"
    assert any("Early renewals" in t.value for t in app.text)
    assert not any("Customers renew." in t.value for t in app.text)
    _control(app.checkbox, "Assess my Net income assumption").check().run()
    assert any("Previous 10-Q · 2025-03-31" in c.value and "before lock" in c.value for c in app.caption)
    _control(app.radio, "How did the evidence affect this assumption?").set_value("Not supported")
    _control(app.text_input, "Reviewer").set_value("Synthetic owner")
    _control(app.text_area, "What did you learn from this result?").set_value("Income was zero.")
    _control(app.text_area, "What will you test next time?").set_value("Check variable costs.")
    _control(app.button, "Preview assessment").click().run()
    assert not app.exception and load_outcomes(paths.outcomes) == (latest,)
    _control(app.checkbox, "I reviewed this assessment and its filing").check()
    _control(app.button, "Save assessment in Notes").click().run()
    assert not app.exception
    first, older = load_outcomes(paths.outcomes)
    assert first == latest and older.observation_end.startswith("2025-08-01")
    assert "000000123425000002/report.htm" in older.source_ref and "Reported USD 0." in older.summary
    _control(app.selectbox, "Saved expectations").select("All held quarters").run()
    assert "2 reviewed · 1 open · 0 held" in progress()
    _control(app.button, "Review oldest open forecast · FICT · 2025-09-30").click().run()
    assert any("The renewal rate held up." in t.value for t in app.text)
    assert not any(c.label == "Assess my Net income assumption" for c in app.checkbox)
    assert any(c.label == "Assess my Revenue assumption" for c in app.checkbox)
    checks[KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not any(c.label.startswith("Assess my") for c in app.checkbox)
    _control(app.selectbox, "Saved expectations").select("All held quarters").run()
    assert "0 reviewed · 0 open · 3 held" in progress()
    assert not any(b.label.startswith("Review oldest open forecast") for b in app.button)
    assert estimates.expectations(tmp_path) == original and load_outcomes(paths.outcomes) == (first, older)


@pytest.fixture
def deposit_test(tmp_path, portfolio, review, monkeypatch, request):
    from src import holdings_business_store as store, holdings_measure_guidance as measures
    from src.holdings_profile import save_positions
    from test_holdings_business_store import READING, _outlook

    tracked = portfolio[0]
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    clock = [BEFORE - timedelta(days=2)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    guide = replace(_outlook(), start=ENTRY.start, end=ENTRY.end, published="2025-06-26",
                    saved_at=clock[0].isoformat(), source="https://example.org/target")
    store.save_measure_guidance(tmp_path, guide, profile_revision=profile.revision, revision=None)
    ref = measures.measure_reference(guide)
    bounds = getattr(request, "param", {})
    test = replace(ENTRY, reason="Customers renew.", measure_rule="floor", measure_ref=ref, **bounds)
    receipt = estimates._GuidancePreview(None, measures._preview(test, (guide,))[1], estimates._test_signature(test))
    paths = _store_linked(tmp_path, portfolio, review, monkeypatch, measure_ref=ref, measure_rule="floor",
                          guidance_receipt=receipt, **bounds)
    clock[0] = _NOW - timedelta(days=1)

    def record(*, when=None, **fields):
        clock[0] = when or clock[0] + timedelta(seconds=1)
        row = replace(READING, start=ENTRY.start, end=ENTRY.end, published="2025-11-03", amount="4",
                      saved_at=clock[0].isoformat(), excerpt="Reported four million. <owner>")
        return store.save_reading(tmp_path, replace(row, **fields), profile_revision=profile.revision,
                                  revision=store.load_readings(tmp_path)[1])

    return paths, record


def test_same_thesis_exposes_a_weaker_reading_that_passed_only_the_new_floor(
        tmp_path, portfolio, deposit_test, review, monkeypatch):
    from src import holdings_business_store as store, holdings_operating_test as operating
    from src.holdings_measure_guidance import measure_reference
    from test_holdings_business_store import READING
    from test_holdings_risk_mix import _weight_rows

    paths, record = deposit_test
    record(amount="-15")
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    guides, readings = store.operating_evidence(tmp_path)
    current = next(e for e in estimates.expectations(tmp_path)[0] if e.measure_ref)
    previous = replace(guides[0], low="-10", start="2025-04-01", end="2025-06-30",
                       published="2025-05-10", saved_at="2025-05-11T12:00:00Z",
                       excerpt="At least minus ten million.", source="https://example.org/first-floor")
    reading = replace(READING, start=previous.start, end=previous.end, amount="-8", published="2025-07-07",
                      saved_at="2025-07-10T12:00:00Z", excerpt="Net outflows of eight million.")
    rows = [replace(current, measure_ref=measure_reference(previous), start=previous.start, end=previous.end,
                    saved_at="2025-06-12T12:00:00Z"), replace(current, saved_at="2025-07-20T12:00:00Z")]
    values = [reading, *readings]
    # Let the portfolio load its normal readers before substituting the history panel's synthetic rows.
    app = _open(tmp_path)
    monkeypatch.setattr(operating, "operating_evidence", lambda *a, **kw: ((previous, *guides), values))
    monkeypatch.setattr(estimates, "expectations", lambda root: (tuple(rows), None))
    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()
    app.checkbox(key="hp-estimate-review-detail").check().run()

    def changes():
        assert not app.exception
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Operating thresholds on the same thesis")

    assert changes() == [["FICT", "Net income", "Net deposits", "2025-06-30", "at least −10 million USD",
                          "−8 million USD", ENTRY.end, "at least −20 million USD", "−15 million USD", "Missed → Met"]]
    assert any("earlier threshold" in c.value and "later reading" in c.value for c in app.caption)
    picker = _control(app.selectbox, "Inspect a change in operating conditions")
    picker.select_index(0).run()
    assert any("−7 million USD" in t.value and "before the later lock" in t.value for t in app.text)
    assert any(b.proto.url == previous.source for b in app.get("link_button"))
    values[0] = replace(reading, saved_at=rows[1].saved_at)
    app.run()
    assert changes() and _control(app.selectbox, picker.label).value is None
    _control(app.selectbox, picker.label).select_index(0).run()
    assert any("unavailable at the later lock" in t.value for t in app.text)
    values[1] = replace(values[1], amount="-10")
    app.run()
    assert not changes() and not any(b.proto.url == previous.source for b in app.get("link_button"))
    values[1] = readings[0]
    rows[0] = replace(rows[0], thesis_ref="f" * 64)
    app.run()
    assert not changes() and not paths.outcomes.exists()


def test_condition_replay_keeps_different_theses_timing_definitions_and_held_reviews_apart():
    from src.holdings_measure_guidance import Comparison, measure_reference
    from src.holdings_operating_test import OperatingTest, _changed_operating_results
    from test_holdings_business_store import READING, _outlook

    early = replace(_outlook(), start=READING.start, end=READING.end, high="10", published="2026-01-12",
                    saved_at="2026-01-15T12:00:00Z")
    later = replace(_outlook(), saved_at="2026-04-15T12:00:00Z")
    new_value = replace(READING, start=later.start, end=later.end, amount="10", published="2026-07-01",
                        saved_at="2026-07-02T12:00:00Z")
    old = replace(ENTRY, start=early.start, end=early.end, saved_at="2026-01-20T20:00:00Z",
                  thesis_ref="a" * 64, measure_ref=measure_reference(early), measure_rule="ceiling", reason="Costs.")
    new = replace(old, start=later.start, end=later.end, saved_at="2026-04-20T20:00:00Z",
                  measure_ref=measure_reference(later))

    def replay(entry=new, value=new_value, state="Open", target=later):
        records = {old: ("Open", None), entry: (state, None)}
        tests = {old: OperatingTest(old.measure_rule, Comparison((early,), READING)),
                 entry: OperatingTest(entry.measure_rule, Comparison((target,), value))}
        return list(_changed_operating_results(records, set(records), tests))

    assert len(replay()) == 1
    assert not replay(replace(new, thesis_ref="b" * 64))
    assert not replay(replace(new, saved_at="2026-03-22T20:00:00Z"))
    assert not replay(replace(new, start="2026-04-02"))
    assert not replay(replace(new, measure_rule="range"))
    assert not replay(value=replace(new_value, amount="0"))
    assert not replay(state="Check Notes")
    assert not replay(target=replace(later, definition="Includes transfers."),
                      value=replace(new_value, definition="Includes transfers."))


def test_quarter_history_keeps_missing_operating_results_and_stale_filings_out_of_the_open_count(
        tmp_path, portfolio, deposit_test, review, monkeypatch):
    paths, record = deposit_test
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    app = _open(tmp_path)
    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()

    def shows(text):
        assert not app.exception
        return any(text in c.value for c in app.caption)

    assert shows("0 reviewed · 1 open · 1 held")
    app.checkbox(key="hp-estimate-review-detail").check().run()
    assert any("Check test" in w.proto.body and "Open" in w.proto.body for w in app.get("html"))
    record()
    app.run()
    assert shows("0 reviewed · 2 open · 0 held")
    assert not any("Check test" in w.proto.body for w in app.get("html"))
    _control(app.selectbox, "Saved expectations").select("FICT · 2025-09-30").run()
    assert not app.exception and any("My operating test" in t.value and "Condition met" in t.value for t in app.text)
    assert any(c.label == "Assess my Net income assumption" for c in app.checkbox)
    packet = review[1][KEY]
    old = (_NOW - timedelta(hours=25)).isoformat()
    review[1][KEY] = reseal_inventory(json.loads(json.dumps(packet).replace(packet["observed_at"], old)))
    portfolio[1][KEY]["filing_success_at"] = old
    app.run()
    assert shows("Check the current filing status")
    assert not any(c.label.startswith("Assess my") for c in app.checkbox)
    assert not any("Condition met" in t.value for t in app.text)
    assert not paths.outcomes.exists()


@pytest.mark.parametrize("deposit_test,amount,summary", [
    (dict(low_usd="9", high_usd="13"), "-21", "Condition missed · 1 of 1 financial results inside your range"),
    (dict(low_usd="9", high_usd="12"), "-20", "Condition met · 1 of 1 financial results outside your range"),
], indirect=["deposit_test"])
def test_history_separates_operating_mismatches_from_the_owners_judgment(
        tmp_path, deposit_test, amount, summary, portfolio, monkeypatch):
    paths, record = deposit_test
    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    record(amount=amount)
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income", "Mixed")
    _confirm(app)
    original = paths.outcomes.read_bytes()
    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()
    app.checkbox(key="hp-estimate-review-detail").check().run()

    def table():
        assert not app.exception
        return next(h.proto.body for h in app.get("html") if "Forecast results and thesis reviews" in h.proto.body)

    assert any(summary in c.value for c in app.caption)
    assert any(all(text in row for text in ("Net income", "Net deposits", "at least −20", "Confirmed", "Mixed"))
               for row in table().split("</tr>"))
    record(amount=amount, excerpt="Different wording, same reading.")
    app.run()
    assert "Check Notes" in table() and "Mixed" not in table()
    assert any(summary in c.value for c in app.caption)
    _control(app.button, "Inspect mismatch · FICT · 2025-09-30").click().run()
    assert not app.exception and _control(app.selectbox, "Saved expectations").value == "FICT · 2025-09-30"
    assert any("Different wording" in t.value for t in app.text)
    record(amount=amount, unit="USD")
    _control(app.selectbox, "Saved expectations").select("All held quarters").run()
    app.checkbox(key="hp-estimate-review-detail").check().run()
    assert "Basis changed" in table() and not any(summary in c.value for c in app.caption)
    assert not any(b.label.startswith("Inspect mismatch") for b in app.button)
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert "Check 10-Q" in table() and "Net deposits" not in table()
    assert paths.outcomes.read_bytes() == original


def test_daily_operating_miss_rechecks_the_exact_reading_before_opening_results(
        tmp_path, deposit_test, portfolio, monkeypatch):
    from src import holdings_operating_test
    from test_holdings_daily import _daily

    paths, record = deposit_test
    reads = []
    original = holdings_operating_test.operating_evidence

    def read(*args, **kwargs):
        reads.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(holdings_operating_test, "operating_evidence", read)
    cue = "Missed my operating test"
    target = "hp-daily-results-" + KEY[1]
    app = _open(tmp_path)
    assert cue not in _daily(app)
    record(amount="-21")
    app.run()
    assert not app.exception and _daily(app).count(cue) == 1 and "Checks coincide" in _daily(app)
    assert "private reading" in _daily(app) and "Net deposits" not in _daily(app)
    assert "Net income within my range" not in _daily(app)
    app.button(key=target).click()
    record(amount="-21", excerpt="A corrected source with the same amount.")
    app.run()
    assert any("Results changed" in w.value for w in app.warning)
    assert not app.session_state["hp-post-earnings"] and cue in _daily(app)
    reads.clear()
    app.button(key=target).click().run()
    assert not app.exception and app.checkbox(key="hp-post-business-first").value
    assert len(reads) == 1 and any("Condition missed" in w.value for w in app.text)
    record(amount="-20")
    app.run()
    assert cue not in _daily(app)
    record(amount="-23", unit="USD")
    app.run()
    assert cue not in _daily(app)
    record(amount="-24")
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    reads.clear()
    app.run()
    assert not app.exception and not reads and cue not in _daily(app)
    assert not paths.outcomes.exists()


def test_daily_follows_each_thesis_assessment_without_disclosing_notes_or_opening_stale_results(
        tmp_path, portfolio, linked, monkeypatch):
    from src import holdings_estimate_outcomes as outcomes
    from src.holdings_profile import save_positions
    from test_holdings_daily import _daily

    app = _open(tmp_path)
    assert "Assessment open" not in _daily(app)
    tracked, _ = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, as_of=profile.as_of, project_root=tmp_path)
    app.run()
    both = _daily(app)
    assert both.count("<strong>FICT</strong>") == 1
    assert "Assessment open · Net income, Revenue" in both or "Assessment open · Revenue, Net income" in both
    app.button(key="hp-daily-results-" + KEY[1]).click().run()
    assert not app.exception and app.session_state["hp-post-issuer"] == KEY
    _preview(app, "Net income")
    assert _daily(app) == both and not linked.outcomes.exists()
    _confirm(app)
    daily = _daily(app)
    assert "Assessment open · Revenue" in daily and "Assessment confirmed · Net income" in daily
    assert all(s not in daily for s in ("Customers renew.", "Separate pricing from retention.", "Renewals protect profit."))
    saved = linked.outcomes.read_bytes()

    def unavailable(*args, **kwargs):
        raise OSError

    app.button(key="hp-daily-results-" + KEY[1]).click()
    monkeypatch.setattr(outcomes, "load_company_notes", unavailable)
    app.run()
    assert not app.exception and any("Results changed" in w.value for w in app.warning)
    assert not app.session_state["hp-post-earnings"] and "Check Notes" in _daily(app)
    assert "Assessment open" not in _daily(app) and linked.outcomes.read_bytes() == saved


def test_post_earnings_checks_the_personal_floor_and_invalidates_corrected_lessons(
        tmp_path, deposit_test, portfolio, review):
    from src.holdings_estimate_outcomes import _previous_lesson
    from test_holdings_daily import _daily
    from test_holdings_estimate_accuracy import _summary

    paths, record = deposit_test
    app = _open(tmp_path)

    def table():
        _render(app)
        return next(h.proto.body for h in app.get("html") if 'aria-label="Results vs my estimates"' in h.proto.body)

    def prior():
        return _previous_lesson(FICT, estimates.expectations(tmp_path)[0], review[0][KEY], review[1][KEY],
                                root=tmp_path, cutoff=_NOW, start=date(2027, 1, 1), basis=ENTRY.basis)

    assert "Awaiting reading" in table()
    assert "Check operating test · Net income" in _daily(app) and "Assessment open · Revenue" in _daily(app)
    assert not any(c.label == "Assess my Net income assumption" for c in app.checkbox)
    assert any(c.label == "Assess my Revenue assumption" for c in app.checkbox)
    actual = record()
    assert "Condition met" in table()  # Outside management's range, but above my minimum.
    assert any("at least −20 million USD" in t.value and "4 million USD" in t.value for t in app.text)
    assert {actual.source, "https://example.org/target"} <= {w.proto.url for w in app.get("link_button")}
    assert not paths.outcomes.exists()
    _preview(app, "Net income")
    _confirm(app)
    assert "Confirmed" in table() and prior()
    saved = paths.outcomes.read_bytes()
    assert "Condition met" in prior()[1].summary
    record(metric="Another metric")
    assert "Confirmed" in table() and prior()
    title = "Operating corrections against my original test"
    assert not _summary(app, title)
    updated = record(source="https://example.org/correction")
    assert "Check Notes" in table() and not prior()
    # The correction is backdated before the assessment. Its receipt does not match.
    assert not _summary(app, "Operating reading at assessment and now")
    assert any("Same amount, updated evidence" in c.value for c in app.caption)
    assert _summary(app, title) == [
        ["Superseded", actual.saved_at, actual.published, "4 million USD", "Met"],
        ["Latest", updated.saved_at, updated.published, "4 million USD", "Met"]]
    assert {actual.source, updated.source} <= {w.proto.url for w in app.get("link_button")}
    assert "Check Notes · Net income" in _daily(app) and "Assessment confirmed" not in _daily(app)
    assert not any(c.label == "Assess my Net income assumption" for c in app.checkbox)
    record(amount="-21", source="https://example.org/lower", excerpt="Revised to minus 21.")
    assert "Condition missed" in table()
    assert any("Latest correction · Met → Missed" in c.value for c in app.caption)
    assert _summary(app, title)[-1][-2:] == ["−21 million USD", "Missed"]
    record(definition="A new definition.", amount="99")
    assert "Basis changed" in table() and "Condition met" not in table()
    assert [r[-1] for r in _summary(app, title)] == ["Met", "Met", "Missed", "Basis changed"]
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    _render(app)
    assert not _summary(app, title)
    assert not any("My operating test" in t.value for t in app.text)
    assert "Assessment open" not in _daily(app) and "Check operating test" not in _daily(app)
    assert paths.outcomes.read_bytes() == saved


def test_review_separates_a_lowered_target_from_a_corrected_amount_and_keeps_the_lock(
        tmp_path, deposit_test, portfolio, monkeypatch):
    from src import holdings_business_store as store
    from test_holdings_estimate_accuracy import _summary

    paths, record = deposit_test
    saved = estimates.expectations(tmp_path)
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    (first,), revision = store.load_measure_guidance(tmp_path)
    when = BEFORE + timedelta(days=16)
    later = replace(first, low="-25", published="2025-07-15", saved_at=when.isoformat(),
                    source="https://example.org/lower", excerpt="Minimum revised to minus twenty-five.")
    with monkeypatch.context() as clock:
        clock.setattr(store, "_now", lambda: when)
        store.save_measure_guidance(tmp_path, later, profile_revision=profile.revision, revision=revision)
    record(amount="-21", excerpt="Reported minus twenty-one.")
    app = _open(tmp_path)
    title = "My operating rule at original and revised targets"

    def comparison():
        _render(app)
        assert not app.exception
        assert any("Condition missed" in t.value and "at least −20 million USD" in t.value for t in app.text)
        assert any("Latest revision · 2025-07-15 · at least −25 million USD" in t.value for t in app.text)
        assert {first.source, later.source} <= {b.proto.url for b in app.get("link_button")}
        return _summary(app, title)

    assert comparison() == [["Latest", "−21 million USD", "Missed", "Met"]]
    assert any("would turn a miss into a pass" in c.value for c in app.caption)
    record(amount="-26", excerpt="Corrected to minus twenty-six.")
    assert comparison() == [["Previous", "−21 million USD", "Missed", "Met"],
                            ["Latest", "−26 million USD", "Missed", "Missed"]]
    assert not any("would turn a miss into a pass" in c.value for c in app.caption)
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    _render(app)
    assert not app.exception and not _summary(app, title)
    assert estimates.expectations(tmp_path) == saved and not paths.outcomes.exists()


def test_original_assessed_reading_survives_multiple_later_corrections_without_reusing_the_assessment(
        tmp_path, deposit_test, portfolio, review, monkeypatch):
    import test_holdings_review_ui
    from test_holdings_daily import _daily
    from test_holdings_estimate_accuracy import _summary

    paths, record = deposit_test
    initial = record()
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    _confirm(app)
    saved = paths.outcomes.read_bytes()

    def comparison():
        _render(app)
        assert not app.exception
        return _summary(app, "Operating reading at assessment and now")

    assert not comparison()
    correction = record(when=_NOW + timedelta(seconds=1), source="https://example.org/replacement")
    assert not comparison()  # The correction is still in the future for this view.
    monkeypatch.setattr(test_holdings_review_ui, "_NOW", _NOW + timedelta(seconds=10))
    assert comparison() == [
        ["At assessment", initial.saved_at, "4 million USD", "Met"],
        ["Latest", correction.saved_at, "4 million USD", "Met"]]
    assert any("Same amount" in c.value and "assessment" in c.value for c in app.caption)
    record(amount="-21", excerpt="Updated reading of minus 21.")
    latest = record(amount="-22", excerpt="Corrected to minus 22.", source="https://example.org/latest")
    assert comparison() == [
        ["At assessment", initial.saved_at, "4 million USD", "Met"],
        ["Latest", latest.saved_at, "−22 million USD", "Missed"]]
    assert any("Latest correction · Missed → Missed" in c.value for c in app.caption)
    assert any("Met → Missed" in c.value and "assessment" in c.value for c in app.caption)
    assert "Check Notes · Net income" in _daily(app)
    assert not any(c.label == "Assess my Net income assumption" for c in app.checkbox)
    assert not any("My assessment · " in t.value for t in app.text)
    assert {initial.source, latest.source} <= {b.proto.url for b in app.get("link_button")}
    from src import holdings_estimate_outcomes as outcomes
    read_notes = outcomes.load_company_notes

    def ambiguous(*args, **kwargs):
        notes = read_notes(*args, **kwargs)
        return replace(notes, outcomes=notes.outcomes * 2)

    with monkeypatch.context() as patch:
        patch.setattr(outcomes, "load_company_notes", ambiguous)
        assert not comparison()
    record(amount="8", definition="Different scope.")
    assert not comparison() and paths.outcomes.read_bytes() == saved


@pytest.mark.parametrize("corrected", [True, False])
def test_estimate_writer_rechecks_the_operating_evidence_behind_a_lesson_under_its_own_lock(
        tmp_path, portfolio, deposit_test, review, monkeypatch, corrected):
    from src.holdings_estimate_outcomes import lesson_reference

    paths, record = deposit_test
    record()
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    _confirm(app)
    lesson, = load_outcomes(paths.outcomes)
    rows, revision = estimates.expectations(tmp_path)
    monkeypatch.setattr(estimates, "_now", lambda: _NOW + timedelta(seconds=1))
    ids = tuple((i.ticker, i.sec_cik) for i in portfolio[0])

    def save():
        estimates._save(tmp_path, ids, revision, KEY, "2027-01-01", "2027-03-31", ENTRY.basis, "15",
                        lesson_ref=lesson_reference(lesson), lesson_change="Revisit deposit growth.",
                        snapshot=review[0][KEY], inventory=review[1][KEY])

    if corrected:
        record(amount="5", excerpt="One million higher.")
        with pytest.raises(ValueError):
            save()
        assert estimates.expectations(tmp_path) == (rows, revision)
    else:
        save()
        assert estimates.expectations(tmp_path)[0][-1].lesson_ref == lesson_reference(lesson)


def test_new_source_during_confirmation_cannot_approve_a_stale_operating_result(
        tmp_path, deposit_test, monkeypatch):
    from src import holdings_estimate_outcomes as outcomes

    paths, record = deposit_test
    record()
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    original = outcomes._confirm

    def correct(*args, **kwargs):
        record(source="https://example.org/revised")
        return original(*args, **kwargs)

    monkeypatch.setattr(outcomes, "_confirm", correct)
    _confirm(app)
    assert not paths.outcomes.exists()
    assert any("operating" in w.value.lower() for w in app.warning)


def test_draft_recalls_the_other_side_of_the_same_thesis_without_replacing_the_selected_lesson(
        tmp_path, portfolio, linked, review, monkeypatch):
    from src.holdings_estimate_outcomes import lesson_reference
    from src.online_research_context_store import _snapshot

    monkeypatch.setattr(estimates, "_now", lambda: _NOW)
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income", "Not supported")
    _confirm(app)
    _preview(app, "Revenue", "Supported")
    _confirm(app)
    saved = linked.outcomes.read_bytes()
    original = estimates.expectations(tmp_path)
    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()
    _control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31)).run()

    def other():
        assert not app.exception
        return "".join(t.value for t in app.text if t.value.startswith("Same thesis and quarter"))

    assert "Revenue · Supported" in other() and "Next test" in other()
    assert any("Last comparable lesson · FICT · Net income" in w.value for w in app.markdown)
    _control(app.selectbox, "US GAAP figure").select("Revenues").run()
    assert "Net income · Not supported" in other()
    assert any("Last comparable lesson · FICT · Revenue" in w.value for w in app.markdown)
    assert not _control(app.text_input, "My expectation in full USD").value

    def correct(facts, filings):
        _after_close(facts, filings)
        facts["NetIncomeLoss"]["units"]["USD"][2]["val"] = 14

    before = review[0][KEY]
    amount = "My expectation in full USD"
    change = "How did the earlier lesson change my reasoning? (optional)"
    _control(app.text_input, amount).set_value("149")
    _control(app.text_input, change).set_value("Recheck revenue and profit separately.")
    monkeypatch.setattr(estimates, "_now", lambda: _NOW + timedelta(seconds=1))
    review[0][KEY] = _snapshot(_context(correct))
    _control(app.button, "Save my expectation").click().run()
    assert not other()
    assert any("Last comparable lesson · FICT · Revenue" in w.value for w in app.markdown)
    assert linked.outcomes.read_bytes() == saved and estimates.expectations(tmp_path) == original
    assert any("Nothing was saved" in w.value for w in app.warning)
    assert _control(app.text_input, amount).value == "149"
    assert _control(app.text_input, change).value == "Recheck revenue and profit separately."
    review[0][KEY] = before
    _control(app.button, "Save my expectation").click().run()
    assert "Net income · Not supported" in other() and estimates.expectations(tmp_path) == original
    assert any("Nothing was saved" in w.value for w in app.warning)
    save = estimates._save

    def corrected_before_lock(*args, **kwargs):
        kwargs["snapshot"] = _snapshot(_context(correct))
        return save(*args, **kwargs)

    with monkeypatch.context() as stale:
        stale.setattr(estimates, "_save", corrected_before_lock)
        _control(app.button, "Save my expectation").click().run()
    assert not app.exception and estimates.expectations(tmp_path) == original
    assert any("earlier results or draft inputs changed" in w.value for w in app.warning)
    _control(app.button, "Save my expectation").click().run()
    assert not app.exception and app.success
    locked = estimates.expectations(tmp_path)[0][-1]
    revenue = next(row for row in load_outcomes(linked.outcomes) if row.outcome_state == "supported")
    assert locked.lesson_ref == lesson_reference(revenue) and locked.usd == "149"
    assert linked.outcomes.read_bytes() == saved


def test_revision_preview_challenges_both_references_and_rechecks_the_recalled_amount(
        tmp_path, portfolio, linked, monkeypatch):
    from src import holdings_guidance as guidance
    from src.holdings_profile import load_position_profile

    monkeypatch.setattr(estimates, "_now", lambda: _NOW + timedelta(seconds=1))
    monkeypatch.setattr(guidance, "_now", lambda: _NOW - timedelta(minutes=1))
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    guide = guidance.Guidance(*KEY, "2027-01-01", "2027-03-31", "Revenues", "2026-12-10", "130", "140", False,
                              "Next quarter guidance.", "https://example.org/range", _NOW.isoformat())
    guidance._save(tmp_path, profile.revision, None, guide)
    original = estimates.expectations(tmp_path)
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Revenue", "Supported")
    _confirm(app)
    saved = linked.outcomes.read_bytes()
    app.session_state["hp-expectations"] = True
    app.radio(key="hp-section").set_value("Financials").run()
    _control(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _control(app.date_input, "Quarter ends").set_value(date(2027, 3, 31)).run()
    _control(app.selectbox, "US GAAP figure").select("Revenues").run()
    _control(app.text_input, "How did the earlier lesson change my reasoning? (optional)").set_value("Check orders.")
    initial = "My estimate before this change in full USD (optional)"

    def preview(earlier, draft):
        _control(app.text_input, initial).set_value(earlier)
        _control(app.text_input, "My expectation in full USD").set_value(draft)
        _control(app.button, "Preview before locking").click().run()
        assert not app.exception and estimates.expectations(tmp_path) == original
        return "\n".join(t.value for t in app.text)

    assert "closer than both only below $139.995" in preview("145", "139.99")
    assert "always ties the crossed boundary" in preview("145", "140")
    reversal = preview("120", "150")
    assert "Moved from below to above guidance" in reversal and "only above $145.00" in reversal
    assert "ties the upper bound" in reversal and "closer than both" not in reversal
    assert "only below $129.995" in preview("150", "129.99")
    assert "closer than both only above $140.005" in preview("135", "140.01")
    _control(app.text_input, initial).set_value("128")
    _control(app.button, "Save my expectation").click().run()
    assert not app.exception and estimates.expectations(tmp_path) == original
    assert any("Preview before locking again" in w.value for w in app.warning)
    assert "closer than both only above $130.005" in preview("128", "130.01")
    _control(app.text_input, initial).set_value("128.00")
    _control(app.button, "Save my expectation").click().run()
    assert not app.exception and app.success
    locked = estimates.expectations(tmp_path)[0][-1]
    assert locked.before_lesson_usd == "128.00" and locked.usd == "130.01"
    assert linked.outcomes.read_bytes() == saved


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
    # The lesson covers 92 days. A 78-day draft is comparable, a 77-day draft is not.
    prepare(start, date(2027, 3, 19))
    assert "Separate pricing from retention." in lesson()
    prepare(start, date(2027, 3, 18))
    assert not lesson() and not any("how I used" in w.label for w in app.expander)
    prepare(start, end)
    assert lesson()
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
    stamp = portfolio[1][KEY]["filing_success_at"]
    portfolio[1][KEY]["filing_success_at"] = (_NOW - timedelta(minutes=4)).isoformat()
    prepare(start, end)
    assert not lesson()
    portfolio[1][KEY]["filing_success_at"] = stamp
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

    def save(*, quarter_end=end, **overrides):
        values = dict(lesson_ref=ref, lesson_change="Split pricing and renewals.", before_lesson_usd="12",
                      snapshot=review[0][KEY], inventory=review[1][KEY])
        estimates._save(tmp_path, ids, revision, KEY, str(start), str(quarter_end), ENTRY.basis, "15",
                        **(values | overrides))

    with pytest.raises(ValueError):
        save()
    clock[0] += timedelta(seconds=1)
    with pytest.raises(ValueError):
        save(quarter_end=date(2027, 3, 18))
    clock[0] = _NOW + timedelta(hours=23, seconds=1)
    with pytest.raises(ValueError):
        save()
    clock[0] = _NOW + timedelta(seconds=1)
    # Historical versions retain their exact lesson, even if today's draft rules would exclude it.
    former = replace(ENTRY, start=str(start), end="2027-03-18", saved_at=clock[0].isoformat(),
                     lesson_ref=ref, lesson_change="Separate pricing and renewals.", before_lesson_usd="12")
    assert estimates._lesson_at_lock(former, FICT, records, review[0][KEY], review[1][KEY], clock[0],
                                     tmp_path)[1] == lesson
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
    assert any("above $13.50" in c.value and "equal" in c.value for c in app.caption)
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
    from src.holdings_profile import save_positions
    from src.research_outcome_review import SCHEMA_VERSION, ResearchOutcome, append_reviewed_outcome

    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    save_positions("local", portfolio[0], profile.positions, as_of=profile.as_of, project_root=tmp_path)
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
                                 anchor["accepted_at"], "Fixture owner", "not_supported" if income else "supported",
                                 "Earlier assessment.", "SEC 10-Q",
                                 f"{anchor['source_url']} · {row.basis} · {row.end}", anchor["accepted_at"],
                                 "Check gross retention." if income else "Review pricing separately.")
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
    assert not any("Review pricing separately" in t.value for t in app.text)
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
    assert any("crossed the reported result" in c.value and "below $14.00" in c.value for c in app.caption)
    assert any("I separated paid renewals" in t.value for t in app.text)
    # The two reviews were recorded two seconds apart. Only the selected forecast's lock applies.
    linked_estimate = updated[2]
    assert not any("Review pricing separately" in t.value for t in app.text)
    updated[2] = replace(linked_estimate, saved_at=(BEFORE + timedelta(seconds=1)).isoformat())
    assert same_quarter() and not any("Review pricing separately" in t.value for t in app.text)
    updated[2] = replace(linked_estimate, saved_at=(BEFORE + timedelta(seconds=2)).isoformat())
    assert same_quarter()
    contrasting, = [t.value for t in app.text if "Review pricing separately" in t.value]
    assert "Before lock" in contrasting and "Revenue · Supported" in contrasting
    assert any("Net income · Not supported" in t.value and "Check gross retention" in t.value for t in app.text)
    updated[2] = linked_estimate
    # Keep the same-quarter revision available even when the previous quarter was much shorter.
    from src import holdings_earnings_challenge as challenge_ui
    original_lesson = challenge_ui._previous_lesson

    def shorter_lesson(*args, **kwargs):
        previous = original_lesson(*args, **kwargs)
        if previous:
            old, assessment, url = previous
            return replace(old, entry=replace(old.entry, start=start)), assessment, url

    with monkeypatch.context() as durations:
        durations.setattr(challenge_ui, "_previous_lesson", shorter_lesson)
        start = "2024-07-15"
        assert challenge() and any("Both estimates were below" in c.value for c in app.caption)
        start = "2024-07-16"
        assert not challenge()
        assert any("more than 14 days" in c.value for c in app.caption)
        assert not any("Both estimates were below" in c.value or "inside a wider range" in c.value
                       for c in app.caption)
        assert any("Check gross retention." in t.value for t in app.text)
        assert any("Lesson source" in b.label for b in app.get("link_button"))
        assert any("Same-quarter forecast revision" in h.proto.body for h in app.get("html"))
    updated[2] = replace(updated[2], before_lesson_usd="12.50")
    assert "$12.50" in same_quarter()
    assert any("increased absolute error by $2.50" in c.value for c in app.caption)
    assert any("moved away" in c.value and "below $11.25" in c.value for c in app.caption)
    updated[2] = replace(updated[2], before_lesson_usd="16")
    assert same_quarter() and any("absolute error was unchanged" in c.value for c in app.caption)
    assert any("crossed the reported result" in c.value and "below $13.00" in c.value for c in app.caption)
    updated[2] = replace(updated[2], before_lesson_usd="")
    assert not same_quarter() and any("no earlier amount" in c.value for c in app.caption)
    updated[2] = replace(updated[2], before_lesson_usd="18", lesson_ref="a" * 64)
    assert not same_quarter()
    assert any("Cannot verify the lesson" in c.value for c in app.caption)
    assert not any("Check gross retention" in t.value for t in app.text)
    updated[2] = replace(updated[2], lesson_ref=lesson_reference(reviewed))
    assert not any("crossed the reported result" in c.value for c in app.caption)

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
            return (_summary(panel, "Forecast revisions after lessons"),
                    _summary(panel, "Did the earlier forecast miss repeat?"))

    amounts, repeats = history()
    assert amounts == [["FICT", "Net income", "Before", "1 of 1", "0", "0", "$5.00", "$3.00", "+$2.00", "1 / 0 / 0"]]
    assert repeats == [["FICT", "Net income", "Before", "Too low", "1", "0", "1", "1"]]

    def portfolio_view():
        return "".join(h.proto.body for h in app.get("html") if "Forecast revisions across holdings" in h.proto.body)

    app.checkbox(key="hp-forecast-exposure").check()
    _render(app)
    app.checkbox(key="hp-forecast-lessons").check()
    _render(app)
    assert all(v in portfolio_view() for v in ("2024-09-30", "2025-09-30", "FICT", "+$2.00"))
    assert "Locked only" in portfolio_view()
    next(s for s in app.selectbox if s.label == "Revisit a lesson and revision").select_index(0)
    _render(app)
    assert any("Check gross retention." in t.value and "I separated paid renewals" in t.value for t in app.text)
    assert any("Earlier lesson" in b.label and "000000123424000003/report.htm" in b.proto.url
               for b in app.get("link_button"))

    def amended(facts, filings):
        _after_close(facts, filings)
        filings.append(_filing(prior_end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    refresh(_context(amended)["filing_inventory"])
    amounts, repeats = history()
    assert amounts == [["FICT", "Net income", "Before", "0 of 1", "0", "1", *(["—"] * 4)]]
    assert not repeats
    assert not challenge()
    assert not portfolio_view() and any("1 unverified" in c.value for c in app.caption)
    assert not any("Same-quarter forecast revision" in h.proto.body for h in app.get("html"))
    assert not any("inside a wider range" in c.value for c in app.caption)
    assert not any("Check gross retention." in t.value for t in app.text)
    assert paths.outcomes.read_bytes() == saved and estimates.expectations(tmp_path) == locked


def test_assessment_distinguishes_prior_filing_time_from_my_interpretation(tmp_path, linked, review):
    original = estimates.expectations(tmp_path)
    app = _open(tmp_path)
    _render(app)
    _preview(app, "Net income")
    label = "How do you explain the gap? (optional)"
    assert _control(app.selectbox, label).value is None
    assert any("Previous 10-Q · 2025-06-30" in c.value and "after lock" in c.value for c in app.caption)
    previous = next(row for row in review[1][KEY]["periods"]["quarterly"] if row["period_end"] == "2025-06-30")
    assert _control(app.get("link_button"), "Check previous 10-Q · 2025-06-30").proto.url == previous["source_url"]
    _control(app.selectbox, label).select("New information after lock")
    _confirm(app)
    assert not linked.outcomes.exists()
    assert any("assessment changed" in c.value for c in app.caption)
    assert any("already public" in c.value for c in app.caption)
    _control(app.button, "Preview assessment").click()
    _render(app)
    assert not _control(app.checkbox, "I reviewed this assessment and its filing").value
    _confirm(app)
    saved, = load_outcomes(linked.outcomes)
    assert "My interpretation · New information after lock." in saved.summary
    assert saved.outcome_state == "mixed" and saved.learning == "Separate pricing from retention."
    assert estimates.expectations(tmp_path) == original
    _render(app)
    assert any("My interpretation · New information after lock." in t.value for t in app.text)


def test_prior_filing_timing_needs_an_adjacent_original_and_strictly_earlier_acceptance():
    from src.holdings_estimate_outcomes import _previous_filing
    inventory = _context()["filing_inventory"]
    prior = next(row for row in inventory["periods"]["quarterly"] if row["period_end"] == "2025-06-30")
    assert _previous_filing(ENTRY, inventory) == (prior, "after lock")
    same = replace(ENTRY, saved_at=prior["accepted_at"])
    assert _previous_filing(same, inventory) == (prior, "same time as lock")
    assert _previous_filing(replace(ENTRY, saved_at="2025-09-28T12:00:00Z"), inventory) == (prior, "before lock")
    assert not _previous_filing(replace(ENTRY, start="2025-07-02"), inventory)
    assert not _previous_filing(replace(ENTRY, sec_cik="0000005678"), inventory)

    def amended(facts, filings):
        filings.append(_filing("2025-06-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    assert not _previous_filing(ENTRY, _context(amended)["filing_inventory"])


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
