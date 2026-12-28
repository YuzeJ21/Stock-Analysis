"""Only synthetic owner estimates and local SEC fixtures, with no external transport."""

from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_expectations as review
from src.online_research_context_store import _snapshot
from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _context
from test_holdings_profile import _add, _position, _save
from test_online_filing_context import _filing


BEFORE = datetime(2025, 6, 30, 16, tzinfo=timezone.utc)
ENTRY = review.Expectation(*KEY, "2025-07-01", "2025-09-30", "NetIncomeLoss", "10", BEFORE.isoformat())


def _held(root):
    tracked = _add(root)
    _save(root, tracked, (_position(tracked[0]),))
    return tracked


def _path(root):
    return root / "outputs/local/personal-research-lists" / review._FILE


def _record(root, revision=None, entry=ENTRY):
    return review._save(root, (KEY,), revision, KEY, entry.start, entry.end, entry.basis, entry.usd,
                        low_usd=entry.low_usd, high_usd=entry.high_usd)


def _app():
    from pathlib import Path

    import streamlit as st

    from src.holdings_expectations import render_expectations
    state = st.session_state
    state["hp-expectations"] = True
    render_expectations(st, state.issuers, state.snapshots, today=state.today, profile_key="local",
                        inventories=state.get("inventories", {}), project_root=Path(state.root),
                        incomplete=state.get("incomplete", set()), checks=state.get("checks"),
                        confirmed=state.get("confirmed", False), coverage=state.get("coverage"))


def _open(root, today, snapshots=None, issuers=(FICT,)):
    app = AppTest.from_function(_app, default_timeout=15)
    for key, value in dict(issuers=issuers, today=today, snapshots=snapshots or {}, root=str(root)).items():
        app.session_state[key] = value
    app.run()
    assert not app.exception
    return app


def _text(app):
    return " ".join(w.value for w in [*app.caption, *app.markdown, *app.warning])


def test_filing_link_requires_a_review_and_keeps_older_assessment_identities(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    fields = dict(filing_review_ref="c" * 64, filing_change="Retained the estimate.", before_review_usd="0")
    linked = replace(ENTRY, **fields)
    old = replace(ENTRY, reason="Earlier view.", measure_ref="a" * 64, measure_rule=review.MEASURE_RULES[0])
    before = review._packet((ENTRY, old))
    assert before["schema"] == "holding-expectations-v6"
    assert not set(fields).intersection(old.identity_fields())
    packet = review._packet((ENTRY, old, linked))
    assert packet["schema"] == "holding-expectations-v7" and packet["entries"][:2] == before["entries"]
    assert review._test_signature(linked) != review._test_signature(replace(linked, before_review_usd="1"))
    for invalid in (dict(filing_review_ref=""), dict(filing_change=""), dict(filing_review_ref="bad"),
                    dict(before_review_usd="1.001"), dict(filing_change="line\nbreak")):
        with pytest.raises(ValueError):
            replace(linked, **invalid)
    with pytest.raises(ValueError):
        review._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, ENTRY.usd, **fields)
    assert not _path(tmp_path).exists()


def _linked_filing_forecast(monkeypatch):
    from src import holdings_hypothesis_store as links, holdings_test_review_store as memory

    hypothesis = links.Hypothesis("Demand", "Orders slowed.",
                                  (links.HypothesisLink(*KEY, "Orders.", "Revenue falls YoY.", "a"*64),
                                   links.HypothesisLink("MOCK", "0000005678", "Supplier.", "Sales fall.", "b"*64)),
                                  "2025-06-15T00:00:00Z")
    old = memory.FilingReview(hypothesis.saved_at, *KEY, "c"*64, "Original assessment.", "2025-08-02T12:00:00Z",
                              "2025-08-01T12:00:00Z", "Q2 revenue fell.", "Check unit demand.")
    revised = replace(old, saved_at="2025-08-05T12:00:00Z", interpretation="Later assessment.", evidence_sha256="d"*64)
    index = {memory.filing_reference(r, hypothesis): (r, hypothesis) for r in (old, revised)}
    monkeypatch.setattr(memory, "filing_review_index", lambda root: index)
    entry = replace(ENTRY, saved_at="2025-08-03T16:00:00Z", filing_review_ref=memory.filing_reference(old, hypothesis),
                    filing_change="I reduced the assumed decline.", before_review_usd="8",
                    review_when="Above", review_usd="12", review_by="2025-11-10")
    return entry, old, revised, index, hypothesis


def test_history_compares_a_filing_revision_only_to_its_verified_later_result(tmp_path, monkeypatch):
    from src import holdings_test_review_store as memory
    from test_holdings_risk_mix import _weight_rows

    monkeypatch.setattr(review, "_now", lambda: NOW)
    entry, old, revised, index, hypothesis = _linked_filing_forecast(monkeypatch)
    saved = [entry]
    monkeypatch.setattr(review, "expectations", lambda root: (tuple(saved), None))
    ctx = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state.confirmed = True
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.checks = {KEY: dict(filing_status="checked",
                                          filing_success_at=ctx["filing_inventory"]["observed_at"])}
    app.session_state.coverage = {KEY: "Checked"}
    app.run()
    assert not any(old.interpretation in t.value for t in app.text)
    app.checkbox(key="hp-filing-feedback").check().run()

    def rows():
        assert not app.exception
        return _weight_rows("".join(h.proto.body for h in app.get("html")), "Forecasts after filing reviews")

    assert rows() == [["FICT", "2025-09-30", "Net income", "$8.00", "$10.00", "$13.00", "$5.00", "$3.00",
                       "$2.00 closer"]]
    assert any(old.interpretation in t.value and old.next_test in t.value and hypothesis.event in t.value
               for t in app.text)
    assert not any(revised.interpretation in t.value for t in app.text)
    assert any("later review" in c.value.lower() for c in app.caption)
    assert any("000000123425000003/report.htm" in b.proto.url for b in app.get("link_button"))
    saved.append(replace(entry, basis="Revenues", usd="110", before_review_usd="125"))
    app.run()
    assert len(rows()) == 2
    assert any("2 forecasts" in c.value and "1 distinct review" in c.value and "1 distinct 10-Q" in c.value
               for c in app.caption)
    assert any("1 closer" in c.value and "1 farther" in c.value for c in app.caption)
    saved.pop()
    for before, result in (("13", "$3.00 farther"), ("16", "Tie"), ("10", "Unchanged"), ("", "No earlier amount")):
        saved[0] = replace(entry, before_review_usd=before)
        app.run()
        assert rows()[0][-1] == result
    saved[0] = entry
    app.session_state.incomplete = {KEY}
    app.run()
    assert not rows() and any("matching 10-Q" in c.value for c in app.caption)
    app.session_state.incomplete = set()
    app.session_state.coverage = {KEY: "Stale"}
    app.run()
    assert not rows()
    app.session_state.coverage = {KEY: "Checked"}
    saved[0] = replace(entry, filing_review_ref=memory.filing_reference(revised, hypothesis))
    app.run()
    assert not rows() and not any(revised.interpretation in t.value for t in app.text)
    saved[0] = entry
    del index[entry.filing_review_ref]
    app.run()
    assert not rows() and not any(old.interpretation in t.value for t in app.text)


def test_filing_review_feedback_keeps_signed_amounts_and_zero_distinct_from_no_revision():
    from src.holdings_filing_feedback import _comparison

    entry = replace(ENTRY, filing_review_ref="c"*64, filing_change="Expect smaller losses.",
                    before_review_usd="0", usd="-0.01")
    assert _comparison(review.MatchedEstimate(entry, Decimal("-0.01")))[3:] == (
        "$0.00", "−$0.01", "−$0.01", "$0.01", "$0.00", "$0.01 closer")
    assert _comparison(review.MatchedEstimate(entry, Decimal("-0.005")))[-1] == "Tie"


def test_online_free_form_requires_explicit_save_and_shows_verified_result_after_reopening(tmp_path, monkeypatch):
    _held(tmp_path)
    path = _path(tmp_path)
    original = {p: p.read_bytes() for p in path.parent.iterdir()}
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    app = _open(tmp_path, BEFORE.date())
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end))
    app.text_input[0].set_value("10")
    assert not path.exists()
    app.button[0].click().run()
    assert not app.exception and app.success
    assert "Waiting for the quarter to close" in _text(app)
    assert review.expectations(tmp_path)[0] == (ENTRY,)
    assert path.stat().st_mode & 0o777 == 0o600
    assert {p: p.read_bytes() for p in path.parent.iterdir() if p != path} == original
    saved = path.read_bytes()
    monkeypatch.setattr(review, "_now", lambda: NOW)
    snapshots = {KEY: _snapshot(_context())}
    text = _text(_open(tmp_path, NOW.date(), snapshots))
    assert "Analyst consensus is unavailable" in text and "2025-06-30 16:00:00 UTC" in text
    assert "Reported USD 13 · Difference +3 (+30.00%)" in text
    assert "000000123425000003/report.htm" in text and "Observed 2026-10-30" in text
    assert "USD 10" not in _text(_open(tmp_path, NOW.date(), snapshots, (OTHER,)))
    assert path.read_bytes() == saved


def test_lock_reason_and_thesis_then_reopen_after_revision_without_rewriting_either_record(tmp_path, monkeypatch):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_company_research_notes import entry

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    path = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    original = replace(entry("local"), recorded_at="2025-05-01T14:00:00Z", effective_at="2025-05-01T14:00:00Z",
                       summary="Renewals keep contribution stable.")
    append_journal_entry(path, original)
    journal = path.read_bytes()
    reason = "Renewals cover fixed costs."
    alternative = "A temporary rebate could explain the same result."
    app = _open(tmp_path, BEFORE.date())
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end))
    app.text_input[0].set_value("10")
    app.text_input[1].set_value(reason)
    app.text_input[2].set_value(alternative)
    app.checkbox[0].check()
    assert not _path(tmp_path).exists()
    app.button[0].click().run()
    assert not app.exception and app.success and not any(t.value for t in app.text_input)
    assert path.read_bytes() == journal
    (locked,), version = review.expectations(tmp_path)
    assert locked.reason == reason and locked.alternative == alternative and locked.thesis_ref
    assert original.summary.encode() not in _path(tmp_path).read_bytes()
    newer = replace(original, entry_id="new", supersedes_entry_id=original.entry_id,
                    recorded_at="2025-07-01T17:00:00Z", summary="Pricing is the new driver.")
    append_journal_entry(path, newer)
    before = path.read_bytes(), _path(tmp_path).read_bytes()
    monkeypatch.setattr(review, "_now", lambda: NOW)
    with pytest.raises(ValueError):
        review._save(tmp_path, (KEY,), version, KEY, "2027-01-01", "2027-03-31", "Revenues", "100",
                     thesis_ref=locked.thesis_ref)

    def history():
        case = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
        return " ".join(t.value for t in case.text if not t.value.startswith("Current thesis"))

    text = history()
    assert all(s in text for s in (reason, alternative, original.summary))
    assert newer.summary not in text
    assert (path.read_bytes(), _path(tmp_path).read_bytes()) == before
    path.unlink()
    text = history()
    assert reason in text and "Linked thesis unavailable" in text and original.summary not in text
    assert _path(tmp_path).read_bytes() == before[1]


def test_thesis_link_is_optional_and_cannot_follow_another_issuer_or_a_future_revision(tmp_path, monkeypatch):
    from src.company_research_notes import CompanyNotesScope, notes_paths
    from src.research_thesis_journal import append_journal_entry
    from test_company_research_notes import entry

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    other = (FICT.ticker, OTHER.sec_cik)
    thesis = replace(entry("local"), recorded_at=BEFORE.isoformat(), effective_at=BEFORE.isoformat())
    for identity in (KEY, other):
        append_journal_entry(notes_paths(CompanyNotesScope("local", *identity), project_root=tmp_path).journal, thesis)
    assert review._current_thesis(tmp_path, KEY, BEFORE.replace(hour=15)) == ("", None)
    other_ref, _ = review._current_thesis(tmp_path, other, BEFORE)
    assert other_ref and other_ref != review._current_thesis(tmp_path, KEY, BEFORE)[0]
    with pytest.raises(ValueError):
        review._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, ENTRY.usd, thesis_ref=other_ref)
    assert not _path(tmp_path).exists()
    _record(tmp_path)
    app = _open(tmp_path, BEFORE.date())
    history = next(s for s in app.selectbox if s.label == "Saved expectations")
    history.select(history.options[1]).run()
    assert not app.exception and "No reasoning or thesis was linked" in _text(app)
    assert not any("Linked thesis" in t.value for t in app.text)


def test_old_estimates_remain_unlinked_after_saving_a_new_reason(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    _record(tmp_path)
    old = json.loads(_path(tmp_path).read_bytes())
    assert old["schema"] == "holding-expectations-v1" and "reason" not in old["entries"][0]
    _, version = review.expectations(tmp_path)
    review._save(tmp_path, (KEY,), version, KEY, ENTRY.start, ENTRY.end, "Revenues", "30", reason="Price mix")
    rows, _ = review.expectations(tmp_path)
    assert rows[0] == ENTRY and rows[1].reason == "Price mix"
    updated = json.loads(_path(tmp_path).read_bytes())
    assert updated["entries"][0] == old["entries"][0]
    assert updated["schema"] == "holding-expectations-v2"
    for changes in (dict(reason="a\nb"), dict(reason=" " * 50), dict(alternative="x" * 321),
                    dict(thesis_ref="not a revision"), dict(reason=None)):
        with pytest.raises(ValueError):
            replace(ENTRY, **changes)


def test_lock_expected_range_and_reopen_only_against_the_same_reported_figure(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    app = _open(tmp_path, BEFORE.date())
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end))
    app.text_input[0].set_value("10")
    low, high = [w for w in app.text_input if "expected USD" in w.label]
    low.set_value("-2.50")
    high.set_value("9.99")
    app.button[0].click().run()
    assert not app.exception and "include your estimate" in _text(app) and not _path(tmp_path).exists()
    next(w for w in app.text_input if w.label == "Highest expected USD").set_value("12.25")
    app.button[0].click().run()
    assert not app.exception and app.success
    saved = _path(tmp_path).read_bytes()
    entry, = review.expectations(tmp_path)[0]
    assert entry == replace(ENTRY, low_usd="-2.50", high_usd="12.25")
    assert "My range · USD -2.50 to 12.25" in _text(app) and "above my range" not in _text(app)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    snapshot = _snapshot(_context())
    expected = "USD 0.75 above my range"
    assert expected in _text(_open(tmp_path, NOW.date(), {KEY: snapshot}))
    assert expected not in review._comparison(replace(entry, basis="ProfitLoss"), FICT, snapshot, None, NOW.date())
    assert expected not in review._assessment(entry, FICT, snapshot, None, NOW, incomplete=True)[0]
    assert _path(tmp_path).read_bytes() == saved


def test_range_boundaries_and_mixed_private_history_preserve_original_lesson_ids(tmp_path, monkeypatch):
    from src.holdings_estimate_outcomes import _assessment_id

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    anchor = dict(accession="filing", accepted_at=NOW.isoformat())
    _record(tmp_path)
    bare = json.loads(_path(tmp_path).read_bytes())["entries"][0]
    legacy = dict(bare, reason="", alternative="", thesis_ref="")
    old_id = "estimate-" + sha256(review._json((legacy, "filing", NOW.isoformat(), "13"))).hexdigest()
    review._save(tmp_path, (KEY,), review.expectations(tmp_path)[1], KEY, ENTRY.start, ENTRY.end, "Revenues", "140",
                 low_usd="130", high_usd="150")
    first, other = review.expectations(tmp_path)[0]
    assert _assessment_id(review.MatchedEstimate(first, Decimal(13)), anchor) == old_id
    packet = json.loads(_path(tmp_path).read_bytes())
    assert packet["entries"][0] == bare and packet["schema"] == "holding-expectations-v3"
    assert "Within my range" in other.range_result(Decimal(130))
    assert "Within my range" in other.range_result(Decimal(150))
    assert "USD 0.01 below my range" in other.range_result(Decimal("129.99"))
    loss = replace(other, basis="NetIncomeLoss", usd="-1", low_usd="-3.5", high_usd="0")
    assert "Within my range" in loss.range_result(Decimal(0))
    assert "USD 1.5 below my range" in loss.range_result(Decimal("-5"))
    for low, high in (("", "10"), ("10", ""), ("10", "10"), ("12", "13"), ("NaN", "10"),
                      ("-1e2", "11"), ("0", "11.125"), (None, "12")):
        with pytest.raises(ValueError):
            replace(ENTRY, low_usd=low, high_usd=high)


def test_lock_a_review_condition_separately_from_the_forecast_and_hold_unverified_results(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    app = _open(tmp_path, BEFORE.date())
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end))
    app.text_input[0].set_value("10")
    app.text_input[1].set_value("Acquisition costs stay elevated.")
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Above")
    next(w for w in app.text_input if w.label == "Review threshold in full USD").set_value("12.99")
    app.date_input[2].set_value(date(2025, 8, 1))
    app.button[0].click().run()
    assert not app.exception and "after quarter end" in _text(app) and not _path(tmp_path).exists()
    app.date_input[2].set_value(date(2025, 11, 10))
    next(b for b in app.button if b.label == "Preview before locking").click().run()
    assert not app.exception and not _path(tmp_path).exists()
    assert "Revisit if net income is above USD 12.99" in _text(app) and "Review by 2025-11-10" in _text(app)
    app.button[0].click().run()
    assert not app.exception and app.success
    (saved,), _ = review.expectations(tmp_path)
    assert (saved.review_when, saved.review_usd, saved.review_by) == ("Above", "12.99", "2025-11-10")
    raw = _path(tmp_path).read_bytes()
    assert json.loads(raw)["schema"] == "holding-expectations-v5"
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert "Review condition met" in _text(app) and "Difference +3" in _text(app)
    app.session_state["incomplete"] = {KEY}
    app.run()
    assert not app.exception and "Review condition met" not in _text(app)
    assert "Review date passed · result currently unverified" in _text(app)
    assert _path(tmp_path).read_bytes() == raw


def test_review_condition_keeps_exact_boundaries_and_legacy_assessment_ids():
    old = replace(ENTRY, lesson_ref="c" * 64, lesson_change="Use the lower bound.", before_lesson_usd="13")
    tested = replace(old, review_when="Below", review_usd="0", review_by="2025-11-05")
    assert review._packet((old,))["schema"] == "holding-expectations-v4"
    assert review._packet((old, tested))["entries"][0] == old.identity_fields()
    assert not any(field.startswith("review_") for field in old.identity_fields())
    assert old.test_result(Decimal(0)) is None
    assert tested.test_result(Decimal("-0.01")) is True and tested.test_result(Decimal(0)) is False
    assert replace(tested, review_when="Above").test_result(Decimal(0)) is False
    assert replace(tested, review_when="Above").test_result(Decimal("0.01")) is True
    for when, amount, due in (("Above", "", ""), ("", "5", ""), ("Above", "5.01", "2025-09-30"),
                              ("Below", "0", "2025-02-29"), ("Below", "NaN", ""), ("Below", None, ""),
                              ("Below", "2.001", ""), ("Around", "10", ""), ("", "", "2025-10-15")):
        with pytest.raises(ValueError):
            replace(ENTRY, review_when=when, review_usd=amount, review_by=due)


def test_continue_a_quarter_in_the_same_session_without_retyping_dates_or_carrying_amount(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    app = _open(tmp_path, BEFORE.date())
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end))
    app.text_input[0].set_value("10")
    app.button[0].click().run()
    assert not app.exception and app.success and not app.text_input[0].value
    coverage = next(n.proto.body for n in app.get("html") if "Estimate coverage" in n.proto.body)
    assert "2025-07-01 to 2025-09-30" in coverage and "Net income" in coverage and "Open" in coverage
    quarter = next(s for s in app.selectbox if s.label == "Fiscal dates")
    quarter.select(quarter.options[1]).run()
    assert not app.exception and [d.label for d in app.date_input] == ["Review by (optional)"]
    assert not app.text_input[0].value
    figure = next(s for s in app.selectbox if s.label == "US GAAP figure")
    assert "Net income" not in figure.options and "Revenue" in figure.options
    assert review.expectations(tmp_path)[0] == (ENTRY,)
    app.text_input[0].set_value("120")
    app.button[0].click().run()
    assert not app.exception and app.success and not any(s.label == "Fiscal dates" for s in app.selectbox)
    assert review.expectations(tmp_path)[0] == (ENTRY, replace(ENTRY, basis="Revenues", usd="120"))


def test_draft_compares_a_loss_to_no_change_with_exact_ties_and_strict_review_conditions():
    from src.holdings_forecast_revision import year_ago_challenge

    draft = replace(ENTRY, usd="-2", low_usd="-2.01", high_usd="-1", review_when="Below", review_usd="-2.01")
    note = year_ago_challenge(draft, Decimal("-2.01"))
    assert "above −$2.005" in note and "either estimate" in note
    assert "Within my range" in note and "Review condition not met" in note
    assert "Review condition met" in year_ago_challenge(draft, Decimal("-2.02"))
    assert "tie at the lower bound" in year_ago_challenge(draft, Decimal("-2.02"))
    assert "same as last year" in year_ago_challenge(draft, Decimal("-2"))
    note = year_ago_challenge(replace(draft, review_when="", review_usd=""), Decimal("0"))
    assert "below −$1.00" in note and "tie at the upper bound" in note
    assert "USD 1 above my range" in note and "Review condition" not in note


def test_written_forecast_checks_signed_amount_range_and_actual_without_supplying_a_cause():
    from src.holdings_forecast_revision import year_ago_reasoning

    row = replace(ENTRY, reason="Net income will grow YoY.", alternative="Net income will fall YoY.",
                  usd="-8", low_usd="-9", high_usd="-7", review_when="Below", review_usd="-7")
    prior = Decimal("-7")
    note = year_ago_reasoning(row, prior)
    assert "Assumption Up" in note and "Alternative Down" in note and "Estimate Down" in note
    assert "excludes an increase" in note and "without triggering your review condition" in note
    wider = replace(row, high_usd="-6.99", review_usd="-6.99")
    note = year_ago_reasoning(wider, prior)
    assert "excludes" not in note and "without triggering" not in note
    note = year_ago_reasoning(row, prior, reported=Decimal("0"))
    assert "Filed Up" in note and "only the assumption" in note and "without triggering" not in note
    assert "neither" in year_ago_reasoning(row, prior, reported=prior)
    same = replace(row, alternative="I expect net income to rise year over year.")
    assert "cannot distinguish" in year_ago_reasoning(same, prior)
    assert "cannot distinguish" in year_ago_reasoning(same, prior, reported=Decimal("-6"))
    assert "excludes a decrease" in year_ago_reasoning(
        replace(row, reason=row.alternative, alternative="", usd="1", low_usd="0", high_usd="3"), Decimal(0))
    assert not year_ago_reasoning(replace(row, basis="ProfitLoss"), prior)
    assert not year_ago_reasoning(replace(row, reason="Net income will grow.", alternative="Margins will fall YoY."), prior)


def test_opposing_prediction_can_fit_a_range_without_firing_the_review_rule():
    from src.holdings_forecast_revision import sequential_reasoning, year_ago_reasoning

    base = replace(ENTRY, low_usd="-5", high_usd="15", review_when="Below", review_usd="-3",
                   reason="Net income will grow YoY.", alternative="Net income will fall YoY.")
    zero = Decimal("0")
    note = year_ago_reasoning(base, zero)
    assert "Alternative without review" in note and "−$3.00 up to but excluding $0.00" in note
    assert "Filed inside" in year_ago_reasoning(base, zero, reported=Decimal("-3"))
    for outcome in ("0", "-3.01", "4"):
        assert "Alternative without review" not in year_ago_reasoning(base, zero, reported=Decimal(outcome))
    # Equality never triggers a strict review. One endpoint alone can remain eligible.
    single = replace(base, review_when="Above", review_usd="-5")
    assert "only −$5.00" in year_ago_reasoning(single, zero)
    assert "−$5.00 through −$2.00" in year_ago_reasoning(replace(single, review_usd="-2"), zero)
    for row in (replace(base, review_usd="0"), replace(single, review_usd="-6"),
                replace(base, review_when="", review_usd=""), replace(base, low_usd="", high_usd=""),
                replace(base, alternative=base.reason), replace(base, alternative="Net income will fall QoQ."),
                replace(base, reason="Segment net income will rise YoY.")):
        assert "Alternative without review" not in year_ago_reasoning(row, zero)
    rising = replace(base, reason="Net income will fall QoQ.", alternative="Net income will rise sequentially.",
                     review_when="Above", review_usd="2")
    assert "above −$4.00 through $2.00" in sequential_reasoning(rising, Decimal("-4"))
    assert "Filed inside" in sequential_reasoning(rising, Decimal("-4"), reported=Decimal(2))
    assert "Alternative without review" not in sequential_reasoning(rising, Decimal(2))
    assert "Alternative without review" not in sequential_reasoning(rising, Decimal(-10), reported=Decimal(-6))


def test_forecast_preview_keeps_written_direction_aligned_through_lock(tmp_path, monkeypatch):
    import test_online_research_tools
    import test_reported_earnings
    from test_holdings_event_estimates import LOCKED, TARGET

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: LOCKED)
    monkeypatch.setattr(test_online_research_tools, "NOW", LOCKED)
    monkeypatch.setattr(test_reported_earnings, "NOW", LOCKED)
    context = _context()
    app = _open(tmp_path, LOCKED.date(), {KEY: _snapshot(context)})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(TARGET.start))
    app.date_input[1].set_value(date.fromisoformat(TARGET.end)).run()
    app.text_input[0].set_value("12")
    app.text_input[1].set_value("Net income will rise YoY.")
    app.text_input[2].set_value("Net income will fall YoY.")
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Below")
    app.text_input[3].set_value("11")
    app.text_input[-2].set_value("10")
    app.text_input[-1].set_value("14")

    def submit(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    submit("Preview before locking")
    assert any("Assumption Up" in t.value and "Estimate Down" in t.value and "disagree" in t.value for t in app.text)
    assert any("$11.00 up to but excluding $13.00" in t.value for t in app.text)
    app.text_input[1].set_value("Net income will fall YoY.")
    submit("Save my expectation")
    assert not _path(tmp_path).exists() and "Preview before locking" in _text(app)
    submit("Preview before locking")
    assert any("cannot distinguish" in t.value for t in app.text)
    assert not any("Alternative without review" in t.value for t in app.text)
    app.text_input[2].set_value("Net income will grow YoY.")
    submit("Save my expectation")
    assert not _path(tmp_path).exists()
    submit("Preview before locking")
    assert any("Assumption Down" in t.value and "Alternative Up" in t.value for t in app.text)
    submit("Save my expectation")
    locked, = review.expectations(tmp_path)[0]
    assert locked.reason == "Net income will fall YoY." and locked.alternative == "Net income will grow YoY."


def test_sequential_draft_checks_an_adjacent_loss_and_rechecks_the_source_and_prediction_at_lock(
        tmp_path, monkeypatch):
    import test_online_research_tools
    import test_reported_earnings
    from test_holdings_earnings_review import _retained
    from test_holdings_event_estimates import LOCKED

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: LOCKED)
    monkeypatch.setattr(test_online_research_tools, "NOW", LOCKED)
    monkeypatch.setattr(test_reported_earnings, "NOW", LOCKED)

    def previous(facts, filings):
        accession = "0000001234-26-000038"
        filings.append(_filing("2026-03-31", "2026-05-01", accession, "10-Q"))
        for concept in ("Revenues", "OperatingIncomeLoss", "NetIncomeLoss"):
            rows = facts[concept]["units"]["USD"]
            rows.append(dict(rows[0], start="2026-01-01", end="2026-03-31", filed="2026-05-01",
                             accn=accession, fy=2026, val=-4 if concept == "NetIncomeLoss" else 100))

    context = _context(previous)
    saved = _snapshot(context)
    app = _open(tmp_path, LOCKED.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    app.date_input[0].set_value(date(2026, 4, 1))
    app.date_input[1].set_value(date(2026, 6, 30)).run()
    app.text_input[0].set_value("-6")
    app.text_input[1].set_value("Net income will rise QoQ.")
    app.text_input[2].set_value("Net income will fall YoY.")
    app.text_input[-2].set_value("-8")
    app.text_input[-1].set_value("-5")

    def submit(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    submit("Preview before locking")
    note, = [t.value for t in app.text if "QoQ from" in t.value]
    assert "−$4.00" in note and "Estimate Down" in note and "Assumption Up" in note
    assert "excludes an increase" in note and "Alternative" not in note
    assert any("YoY from" in t.value and "Alternative Down" in t.value and "Assumption" not in t.value
               for t in app.text)
    assert any("2026-03-31" in b.proto.label and "000000123426000038" in b.proto.url
               for b in app.get("link_button"))
    app.text_input[1].set_value("Net income will fall sequentially.")
    submit("Save my expectation")
    assert not _path(tmp_path).exists()
    submit("Preview before locking")
    assert any("QoQ from" in t.value and "Assumption Down" in t.value for t in app.text)
    changed = _context(previous)
    changed["business_trend"]["reported_earnings"]["quarterly:2026-03-31"]["fields"]["net_income"]["value"] = -7
    app.session_state["snapshots"] = {KEY: _retained(saved, changed)}
    submit("Save my expectation")
    assert not _path(tmp_path).exists() and app.text_input[0].value == "-6"
    submit("Preview before locking")
    assert not any("QoQ from" in t.value for t in app.text)
    assert any("adjacent" in c.value for c in app.caption)
    assert any("YoY from" in t.value for t in app.text)
    submit("Save my expectation")
    saved_entry, = review.expectations(tmp_path)[0]
    assert saved_entry.reason == "Net income will fall sequentially."


def test_year_ago_amount_in_a_standalone_preview_must_still_match_at_lock(tmp_path, monkeypatch):
    import test_online_research_tools
    import test_reported_earnings
    from test_holdings_earnings_review import _retained
    from test_holdings_event_estimates import LOCKED, TARGET

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: LOCKED)
    monkeypatch.setattr(test_online_research_tools, "NOW", LOCKED)
    monkeypatch.setattr(test_reported_earnings, "NOW", LOCKED)
    context = _context()
    saved = _snapshot(context)
    app = _open(tmp_path, LOCKED.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(TARGET.start))
    app.date_input[1].set_value(date.fromisoformat(TARGET.end)).run()
    app.text_input[0].set_value("14")

    def submit(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    submit("Preview before locking")
    assert any("+7.69%" in h.proto.body for h in app.get("html"))
    assert any("above $13.50" in t.value and "last year" in t.value for t in app.text)
    app.text_input[0].set_value("12")
    submit("Save my expectation")
    assert not _path(tmp_path).exists() and "Preview before locking" in _text(app)
    assert app.text_input[0].value == "12"
    submit("Preview before locking")
    assert any("below $12.50" in t.value for t in app.text)
    app.text_input[0].set_value("14")
    submit("Preview before locking")
    changed = _context()
    changed["business_trend"]["reported_earnings"]["quarterly:2025-09-30"]["fields"]["net_income"]["value"] = 12
    app.session_state["snapshots"] = {KEY: _retained(saved, changed)}
    submit("Save my expectation")
    assert not _path(tmp_path).exists() and "Preview before locking" in _text(app)
    assert app.text_input[0].value == "14"
    submit("Preview before locking")
    assert not any("+7.69%" in h.proto.body for h in app.get("html"))
    assert not any("closer than last year" in t.value for t in app.text)
    submit("Save my expectation")
    assert app.success and review.expectations(tmp_path)[0][0].usd == "14"


def test_check_an_unsaved_estimate_with_a_locked_counterpart_and_prior_year(tmp_path, monkeypatch):
    import test_online_research_tools
    import test_reported_earnings
    from test_holdings_event_estimates import LOCKED, TARGET

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: LOCKED)
    monkeypatch.setattr(test_online_research_tools, "NOW", LOCKED)
    monkeypatch.setattr(test_reported_earnings, "NOW", LOCKED)
    context = _context()
    _record(tmp_path, entry=TARGET)
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path, LOCKED.date(), {KEY: _snapshot(context)})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    choice = next(c for c in app.selectbox if c.label == "Fiscal dates")
    choice.select(choice.options[1]).run()
    app.text_input[0].set_value("0")
    app.text_input[1].set_value("Margin pressure.")
    app.text_input[-2].set_value("-5")
    app.text_input[-1].set_value("4")

    def preview():
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and not app.success and _path(tmp_path).read_bytes() == original
        return "".join(n.proto.body for n in app.get("html") if "Unsaved preview" in n.proto.body)

    table = preview()
    assert all(s in table for s in ("Draft", "156", "130", "Net income", "2026-06-15", "-100.00%", "-5 to 4"))
    assert any("Prior year 10.00%" in t.value and "−10.00 pp" in t.value for t in app.text)
    assert any("below $6.50" in t.value and "USD 9 above my range" in t.value for t in app.text)
    assert any("000000123425000003/report.htm" in b.proto.url for b in app.get("link_button"))
    app.session_state["incomplete"] = {KEY}
    assert "-100.00%" not in preview()
    assert not any("below $6.50" in t.value for t in app.text)
    assert any("My implied margin · 0.00%" in t.value and "Prior year" not in t.value for t in app.text)
    app.text_input[0].set_value("8")
    assert not preview() and app.warning
    app.text_input[0].set_value("3")
    next(b for b in app.button if b.label == "Save my expectation").click().run()
    assert not app.exception and app.success
    original_row, new = review.expectations(tmp_path)[0]
    assert original_row == TARGET and new.usd == "3" and new.reason == "Margin pressure."
    assert new.low_usd == "-5" and new.high_usd == "4" and new.basis == "NetIncomeLoss"


def test_draft_revenue_checks_the_latest_guidance_and_range_without_creating_a_lock(tmp_path, monkeypatch):
    from datetime import timedelta
    from src import holdings_guidance as guidance
    from test_holdings_event_estimates import LOCKED, TARGET

    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: LOCKED)
    row = guidance.Guidance(*KEY, TARGET.start, TARGET.end, TARGET.basis, "2026-06-01", "140", "150", False,
                            "Revenue for the full quarter.", "https://example.org/initial",
                            (LOCKED - timedelta(days=2)).isoformat())
    amended = replace(row, low="143", high="152", published="2026-06-12", source="https://example.org/revised",
                      saved_at=(LOCKED - timedelta(days=1)).isoformat())
    rows = [row, amended, replace(amended, high="200", saved_at=LOCKED.isoformat())]
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: (rows, None))
    app = _open(tmp_path, LOCKED.date())
    next(s for s in app.selectbox if s.label == "US GAAP figure").select(TARGET.basis).run()
    app.date_input[0].set_value(date.fromisoformat(TARGET.start))
    app.date_input[1].set_value(date.fromisoformat(TARGET.end))
    app.text_input[0].set_value("156")
    app.text_input[-2].set_value("152")
    app.text_input[-1].set_value("164")

    def preview():
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and not _path(tmp_path).exists()
        return "\n".join(t.value for t in app.text)

    text = preview()
    assert "boundary at preview $152.00" in text and "Equal absolute error at $154.00" in text
    assert "Ranges meet at $152.00" in text and "at lock" not in text
    assert any(b.proto.url == amended.source for b in app.get("link_button"))
    app.text_input[-2].set_value("153")
    assert "Ranges are $1.00 apart" in preview()
    app.text_input[0].set_value("148")
    app.text_input[-2].set_value("145")
    text = preview()
    assert "Within range" in text and "Overlap $145.00 to $152.00" in text and "boundary" not in text
    rows[1] = replace(amended, low="", high="", withdrawn=True, wording="Guidance withdrawn.")
    text = preview()
    assert "Withdrawn" in text and "Overlap" not in text and "$150.00" not in text
    rows[:] = [replace(row, basis="SalesRevenueNet")]
    assert "Guidance at preview" not in preview()
    assert not any(b.proto.url == row.source for b in app.get("link_button"))


@pytest.mark.parametrize("basis", ["Revenues", "NetIncomeLoss"])
def test_forecast_preview_recalls_only_exact_period_operating_guidance_and_rechecks_withdrawals(
        tmp_path, monkeypatch, basis):
    from datetime import timedelta
    from src import holdings_business_store as store
    from test_holdings_business_store import _outlook
    from test_holdings_event_estimates import LOCKED, TARGET
    from test_holdings_profile import _load

    tracked = _held(tmp_path)
    sheet = _load(tmp_path, tracked)
    clock = [LOCKED - timedelta(minutes=30)]
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    monkeypatch.setattr(review, "_now", lambda: clock[0])

    def append(draft):
        clock[0] += timedelta(seconds=1)
        store.save_measure_guidance(tmp_path, replace(draft, saved_at=clock[0].isoformat()),
                                    profile_revision=sheet.revision, revision=store.load_measure_guidance(tmp_path)[1])

    target = replace(_outlook(), start=TARGET.start, end=TARGET.end, published="2026-06-01",
                     excerpt="Company target <script>inert</script>.", saved_at=clock[0].isoformat())
    append(target)
    append(replace(target, start="2026-07-02", metric="Other period", excerpt="Other period."))
    app = _open(tmp_path, LOCKED.date())
    next(s for s in app.selectbox if s.label == "US GAAP figure").select(basis).run()
    app.date_input[0].set_value(date.fromisoformat(TARGET.start))
    app.date_input[1].set_value(date.fromisoformat(TARGET.end))
    app.text_input[0].set_value("99")
    app.text_input[1].set_value("Customer funding holds up.")

    def preview():
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and not _path(tmp_path).exists()
        return "".join(n.proto.body for n in app.get("html") if "Operating guidance at preview" in n.proto.body)

    assert not preview()  # Provisional holdings never open the private operating history.
    app.session_state["confirmed"] = True
    clock[0] += timedelta(minutes=1)
    table = preview()
    assert "Net deposits" in table and "-20 to 0" in table and "Other period" not in table
    assert any(target.excerpt in t.value for t in app.text)
    assert not any(target.excerpt in m.value for m in app.markdown)
    assert any(w.proto.url == target.source for w in app.get("link_button"))
    append(replace(target, low="", high="", withdrawn=True, published="2026-06-12", excerpt="Outlook withdrawn."))
    clock[0] += timedelta(minutes=1)
    app.button[0].click().run()
    assert not app.exception and not _path(tmp_path).exists() and "Guidance changed" in _text(app)
    assert app.text_input[0].value == "99" and app.text_input[1].value == "Customer funding holds up."
    assert "Withdrawn" in preview()
    append(replace(target, start="2026-10-01", end="2026-12-31"))
    clock[0] = LOCKED
    app.button[0].click().run()
    assert not app.exception and app.success
    assert review.expectations(tmp_path)[0] == (replace(TARGET, basis=basis, usd="99", reason="Customer funding holds up."),)
    assert len(store.load_measure_guidance(tmp_path)[0]) == 4


@pytest.mark.parametrize("change", ["new", "withdrawn", "revised", "unrelated", "direct"])
def test_save_rechecks_the_exact_previewed_guidance_under_the_private_lock(tmp_path, monkeypatch, change):
    from datetime import timedelta
    from src import holdings_guidance as guidance
    from src.holdings_profile import load_position_profile
    from test_holdings_event_estimates import LOCKED, TARGET

    tracked = _held(tmp_path)
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    clock = [LOCKED - timedelta(minutes=3)]
    monkeypatch.setattr(review, "_now", lambda: clock[0])
    monkeypatch.setattr(guidance, "_now", lambda: clock[0])
    row = guidance.Guidance(*KEY, TARGET.start, TARGET.end, TARGET.basis, "2026-06-01", "140", "150", False,
                            "Initial range.", "https://example.org/initial", clock[0].isoformat())
    if change != "new":
        guidance._save(tmp_path, profile.revision, None, row)
    clock[0] += timedelta(minutes=1)
    app = _open(tmp_path, LOCKED.date())
    next(s for s in app.selectbox if s.label == "US GAAP figure").select(TARGET.basis).run()
    app.date_input[0].set_value(date.fromisoformat(TARGET.start))
    app.date_input[1].set_value(date.fromisoformat(TARGET.end))
    app.text_input[0].set_value("156")
    app.text_input[1].set_value("Unit growth.")

    def submit(label="Save my expectation"):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    if change != "direct":
        submit("Preview before locking")
    if change == "unrelated":
        # Editing the estimate or just the range invalidates a comparison with active guidance.
        app.text_input[0].set_value("148")
        submit()
        assert not _path(tmp_path).exists() and "Preview before locking" in _text(app)
        submit("Preview before locking")
        assert any("Within range" in t.value for t in app.text)
        app.text_input[-2].set_value("144")
        app.text_input[-1].set_value("160")
        submit()
        assert not _path(tmp_path).exists() and "Preview before locking" in _text(app)
        app.text_input[-2].set_value("")
        app.text_input[-1].set_value("")
        app.text_input[0].set_value("156.00")
        submit("Preview before locking")
        app.text_input[0].set_value("156")
    clock[0] += timedelta(minutes=1)
    update = replace(row, published="2026-06-14", wording="Updated guidance.", high="165")
    if change == "withdrawn":
        update = replace(update, low="", high="", withdrawn=True, wording="Withdrawn.")
    elif change == "unrelated":
        update = replace(update, start="2026-10-01", end="2026-12-31")
    guidance._save(tmp_path, profile.revision, guidance.saved_guidance(tmp_path)[1], update)
    saved = guidance.saved_guidance(tmp_path)
    clock[0] = LOCKED
    submit()
    if change not in ("direct", "unrelated"):
        assert not _path(tmp_path).exists() and "Guidance changed" in _text(app)
        assert app.text_input[0].value == "156" and app.text_input[1].value == "Unit growth."
        submit()
        assert not _path(tmp_path).exists()
        submit("Preview before locking")
        assert any(update.wording in w.value for w in app.text)
        submit()
    assert app.success and review.expectations(tmp_path)[0] == (replace(TARGET, reason="Unit growth."),)
    assert guidance.saved_guidance(tmp_path) == saved


def test_no_open_dates_inferred_for_missing_sold_changed_or_expired_holdings(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    _record(tmp_path)
    app = _open(tmp_path, BEFORE.date(), issuers=(FICT, OTHER))
    panel = next(n.proto.body for n in app.get("html") if "Estimate coverage" in n.proto.body)
    assert "MOCK" in panel and "No dates entered" in panel
    for issuers in ((OTHER,), (replace(FICT, sec_cik=OTHER.sec_cik),)):
        app = _open(tmp_path, BEFORE.date(), issuers=issuers)
        assert not any("Estimate coverage" in n.proto.body for n in app.get("html"))
    cutoff = datetime(2025, 9, 30, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(review, "_now", lambda: cutoff)
    app = _open(tmp_path, cutoff.date())
    assert not any("Estimate coverage" in n.proto.body for n in app.get("html"))
    assert "Waiting for the quarter to close" in _text(app)


@pytest.mark.parametrize("clear_first", [False, True])
def test_changing_fiscal_dates_cannot_carry_rejected_estimate_and_bounds_to_another_quarter(
        tmp_path, monkeypatch, clear_first):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    app = _open(tmp_path, BEFORE.date())
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end)).run()
    next(w for w in app.selectbox if w.label == "Revisit if reported amount is").select("Below")
    for widget, value in zip(app.text_input, ("10", "Renewals", "Price mix", "6", "7", "9"), strict=True):
        widget.set_value(value)
    app.date_input[2].set_value(date(2025, 11, 1))
    app.button[0].click().run()
    assert not app.exception and "include your estimate" in _text(app)
    assert app.text_input[1].value == "Renewals" and app.text_input[-1].value == "9"
    if clear_first:
        app.date_input[1].set_value(None).run()
    app.date_input[0].set_value(date(2025, 10, 1))
    app.date_input[1].set_value(date(2025, 12, 31))
    app.text_input[-1].set_value("12")
    app.button[0].click().run()
    assert not app.exception and not _path(tmp_path).exists()
    assert all(w.value == "" for w in app.text_input)
    assert app.date_input[2].value is None
    assert next(w for w in app.selectbox if w.label == "Revisit if reported amount is").value == "Off"
    assert app.date_input[0].value == date(2025, 10, 1)
    assert app.date_input[1].value == date(2025, 12, 31)
    app.text_input[0].set_value("13")
    app.button[0].click().run()
    assert not app.exception and app.success
    saved, = review.expectations(tmp_path)[0]
    assert saved == replace(ENTRY, start="2025-10-01", end="2025-12-31", usd="13")


def test_reference_before_locking_follows_the_selected_issuer_and_clears_drafts(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    saved = _snapshot(_context())
    app = _open(tmp_path, NOW.date(), {KEY: saved}, (FICT, OTHER))
    assert "Latest saved 10-Q definitions" in _text(app)
    assert "2025-07-01 to 2025-09-30" in _text(app) and "000000123425000003/report.htm" in _text(app)
    assert "Revenue (Revenues)" in _text(app) and "Net income (NetIncomeLoss)" in _text(app)
    app.text_input[0].set_value("54321")
    app.text_input[1].set_value("Only for the first business")
    app.text_input[2].set_value("Only for its original estimate")
    app.selectbox[0].select((OTHER.ticker, OTHER.sec_cik)).run()
    assert not app.exception and not any(t.value for t in app.text_input)
    assert "Latest saved 10-Q definitions" not in _text(app) and not _path(tmp_path).exists()


def test_reference_withholds_newer_or_amended_quarters_and_respects_observation_time():
    def mutate(facts, filings):
        filings.append(_filing("2025-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    def newer(facts, filings):
        filings.append(_filing("2026-03-31", "2026-05-01", "0000001234-26-000039", "10-Q"))

    def ambiguous(facts, filings):
        filings.append(_filing("2025-10-26", "2025-10-28", "0000001234-25-000003", "8-K", items="2.02"))

    saved = _snapshot(_context())
    for checked, cutoff in ((_context(mutate)["filing_inventory"], NOW), (_context(newer)["filing_inventory"], NOW),
                            (_context(ambiguous)["filing_inventory"], NOW),
                            (None, NOW.replace(hour=0)), ({}, NOW)):
        result, reason = review._direct_quarter(FICT, saved, checked, cutoff)
        assert result is None and reason
    result, _ = review._direct_quarter(FICT, saved, None, NOW)
    assert result.matches(ENTRY)
    assert not result.matches(replace(ENTRY, sec_cik=OTHER.sec_cik))


def test_immutable_rows_reject_stale_saves_changes_in_holdings_and_backdating(tmp_path, monkeypatch):
    issuers = _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    _record(tmp_path)
    _, revision = review.expectations(tmp_path)
    revenue = replace(ENTRY, basis="Revenues", usd="120")
    for old_revision, new in ((None, revenue), (revision, replace(revenue, start="2025-07-02")),
                              (revision, replace(ENTRY, usd="42")),
                              (revision, replace(ENTRY, basis="ProfitLoss"))):
        with pytest.raises(ValueError):
            _record(tmp_path, old_revision, new)
    assert _record(tmp_path, revision, revenue) == (ENTRY, revenue)
    rows, revision = review.expectations(tmp_path)
    assert rows == (ENTRY, revenue)
    original = _path(tmp_path).read_bytes()
    future = replace(ENTRY, start="2025-10-01", end="2025-12-31")
    monkeypatch.setattr(review, "_now", lambda: datetime(2025, 12, 31, tzinfo=timezone.utc))
    with pytest.raises(ValueError):
        _record(tmp_path, revision, future)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    _save(tmp_path, issuers, ())
    with pytest.raises(ValueError):
        _record(tmp_path, revision, future)
    assert _path(tmp_path).read_bytes() == original


@pytest.mark.parametrize("change", [dict(usd="NaN"), dict(usd="2e6"), dict(usd="123.456"), dict(basis="EBITDA"),
                                    dict(start="2025-01-03"), dict(end="2025-12-31"), dict(saved_at=NOW.isoformat())])
def test_require_plain_usd_exact_supported_basis_and_future_direct_quarter(change):
    with pytest.raises(ValueError):
        replace(ENTRY, **change)


def test_in_progress_estimate_has_distinct_timing_and_is_locked_before_the_closing_date(tmp_path, monkeypatch):
    _held(tmp_path)
    clock = datetime(2025, 9, 29, 21, tzinfo=timezone.utc)
    monkeypatch.setattr(review, "_now", lambda: clock)
    saved, = _record(tmp_path)
    assert saved.saved_at == clock.isoformat()
    assert "During the quarter" in _text(_open(tmp_path, clock.date()))
    monkeypatch.setattr(review, "_now", lambda: datetime(2025, 9, 30, 0, tzinfo=timezone.utc))
    previous = _path(tmp_path).read_bytes()
    with pytest.raises(ValueError):
        _record(tmp_path, review.expectations(tmp_path)[1], replace(ENTRY, basis="Revenues"))
    assert _path(tmp_path).read_bytes() == previous
    monkeypatch.setattr(review, "_now", lambda: NOW)
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert "During the quarter" in _text(app) and "Difference +3" in _text(app)


@pytest.mark.parametrize("damage", ("checksum", "future_clock", "symlink", "permissions"))
def test_untrusted_records_prevent_read_or_overwrite(tmp_path, monkeypatch, damage):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    _record(tmp_path)
    path = _path(tmp_path)
    if damage == "symlink":
        other = path.rename(path.with_suffix(".backup"))
        path.symlink_to(other)
    elif damage == "permissions":
        path.chmod(0o644)
    else:
        packet = json.loads(path.read_bytes())
        packet["entries"][0]["saved_at"] = "2025-06-30T19:00:00+00:00"
        if damage == "future_clock":
            packet.pop("sha256")
            packet["sha256"] = sha256(review._json(packet)).hexdigest()
        path.write_bytes(review._json(packet))
    original = path.read_bytes()
    with pytest.raises(ValueError):
        review.expectations(tmp_path)
    with pytest.raises(ValueError):
        _record(tmp_path)
    assert path.read_bytes() == original


def test_only_exact_quarter_issuer_observation_and_us_gaap_definition_compare():
    saved = _snapshot(_context())

    def result(entry=ENTRY, issuer=FICT, snapshot=saved, inventory=None, today=NOW.date()):
        return review._comparison(entry, issuer, snapshot, inventory, today)

    assert "Reported USD 130 · Difference +10 (+8.33%)" in result(replace(ENTRY, usd="120", basis="Revenues"))
    for target, delta in (("-1", "+14"), ("0", "+13")):
        text = result(replace(ENTRY, usd=target))
        assert f"Difference {delta}" in text and "%" not in text
    for text in (result(replace(ENTRY, start="2025-07-02")), result(replace(ENTRY, basis="ProfitLoss")),
                 result(replace(ENTRY, basis="SalesRevenueNet")), result(issuer=OTHER),
                 result(snapshot=dict(saved, snapshot_sha256="0" * 64)), result(inventory={}),
                 result(today=date(2026, 4, 1)), result(snapshot=None)):
        assert "Reported USD" not in text


@pytest.mark.parametrize("sales, profit, revenue_effect, margin_effect", [
    ("100", "20", "6.00", "-13.00"),
    ("140", "10", "-0.71", "3.71"),
    ("120", "-10", "-0.83", "23.83"),
    ("130", "0", "0.00", "13.00"),
    ("120", "13", "1.08", "-1.08"),
])
def test_income_gap_reconciles_signed_effects_from_the_two_exact_estimates(sales, profit, revenue_effect, margin_effect):
    entries = (replace(ENTRY, basis="Revenues", usd=sales), replace(ENTRY, usd=profit))
    matched = review.expectation_review(FICT, entries, _snapshot(_context()), None,
                                        now=NOW, baseline=None, incomplete=False)
    bridge = matched.income_bridge()
    assert bridge.revenue_effect == Decimal(revenue_effect)
    assert bridge.margin_effect == Decimal(margin_effect)
    assert bridge.revenue_effect + bridge.margin_effect == Decimal("13") - Decimal(profit)
    assert bridge.reported_margin == 10


def test_income_gap_needs_both_matches_and_positive_sales_but_preserves_individual_differences():
    saved = _snapshot(_context())
    sales = replace(ENTRY, basis="Revenues", usd="100")
    for candidate in (replace(sales, usd="0"), replace(sales, usd="-1"), replace(sales, basis="SalesRevenueNet"),
                      replace(sales, start="2025-07-02"), replace(sales, sec_cik=OTHER.sec_cik),
                      replace(sales, start="2025-04-01", end="2025-06-30", saved_at="2025-03-31T16:00:00Z")):
        result = review.expectation_review(FICT, (ENTRY, candidate), saved, None,
                                           now=NOW, baseline=None, incomplete=False)
        assert result.income_bridge() is None
        assert any("Difference +3" in line for line in result.lines)


def test_income_gap_keeps_the_income_definition_and_withholds_nonpositive_reported_revenue():
    sales = review.MatchedEstimate(replace(ENTRY, basis="SalesRevenueNet", usd="100"), Decimal(110))
    profit = review.MatchedEstimate(replace(ENTRY, basis="ProfitLoss", usd="20"), Decimal(18))
    result = review.ExpectationReview(ENTRY.end, figures=(profit, sales))
    bridge = result.income_bridge()
    assert "noncontrolling interests" in bridge.income.label
    assert bridge.revenue_effect == 2 and bridge.margin_effect == -4
    for value in (0, -1):
        assert replace(result, figures=(profit, replace(sales, reported=Decimal(value)))).income_bridge() is None
    assert replace(result, figures=(profit, profit)).income_bridge() is None


def test_prompt_uses_exact_acceptance_and_never_substitutes_an_older_match():
    saved = _snapshot(_context())
    instant = datetime(2025, 11, 1, 12, tzinfo=timezone.utc)
    future = replace(ENTRY, start="2027-01-01", end="2027-03-31")
    latest = replace(ENTRY, start="2026-01-01", end="2026-03-31")
    other = replace(latest, sec_cik=OTHER.sec_cik)

    def check(*entries, baseline=None, incomplete=False, now=NOW, inventory=None):
        return review.expectation_review(FICT, entries, saved, inventory, now=now, baseline=baseline,
                                         incomplete=incomplete)

    assert check(ENTRY, baseline=instant) is None
    assert check(future, other) is None
    assert check(ENTRY, future, other, baseline=instant.replace(hour=11)).lines
    assert not check(ENTRY, latest).lines and "2026-03-31" in check(ENTRY, latest).gap
    assert not check(ENTRY, incomplete=True).lines
    assert not check(ENTRY, now=NOW.replace(hour=0)).lines
    mismatched = replace(ENTRY, basis="SalesRevenueNet")
    partial = check(ENTRY, mismatched)
    assert len(partial.lines) == 1 and "definition" in partial.gap

    def change(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    amended = check(ENTRY, inventory=_context(change)["filing_inventory"])
    assert not amended.lines and "amendment" in amended.gap


def test_later_quarter_preserves_exact_older_comparison_but_amendment_blocks_affected_period():
    saved = _snapshot(_context())
    earlier = replace(ENTRY, start="2025-04-01", end="2025-06-30", saved_at="2025-02-15T20:00:00+00:00")

    def amend(facts, filings):
        filings.append(_filing(earlier.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    amended = _context(amend)["filing_inventory"]
    assert "Reported USD 0 · Difference -10" in review._comparison(earlier, FICT, saved, None, NOW.date())
    assert "amendment" in review._comparison(earlier, FICT, saved, amended, NOW.date())
    assert "Reported USD 13" in review._comparison(ENTRY, FICT, saved, amended, NOW.date())


@pytest.mark.parametrize("key", ("COMMERCIAL_RESEARCH_MODE", "STOCK_RESEARCH_WORKSPACE_ID"))
def test_private_profile_gate_blocks_even_a_direct_read_or_save(monkeypatch, key):
    monkeypatch.setenv(key, "true")
    review.render_expectations(None, (FICT,), {}, today=NOW.date(), inventories={}, profile_key="local",
                               project_root=None)
    with pytest.raises(ValueError):
        review.expectations(None)
    with pytest.raises(ValueError):
        _record(None)
