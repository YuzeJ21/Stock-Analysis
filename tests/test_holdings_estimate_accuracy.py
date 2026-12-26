"""Synthetic personal estimates, with signed and absolute differences from direct 10-Q amounts."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
import re

import pytest

from src import holdings_expectations as review
from src.online_research_context_store import _snapshot
from test_holdings_expectations import ENTRY, _held, _open, _path, _record, _text
from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _context
from test_online_filing_context import _filing


FIRST = replace(ENTRY, start="2025-01-01", end="2025-03-31", saved_at="2024-12-01T12:00:00Z", usd="-6")
SECOND = replace(ENTRY, start="2025-04-01", end="2025-06-30", saved_at="2025-03-12T12:00:00Z", usd="0")
FUTURE = replace(ENTRY, start="2027-01-01", end="2027-03-31", usd="2")


def _seed(tmp_path, monkeypatch, entries):
    _held(tmp_path)
    for row in entries:
        monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(row.saved_at))
        _record(tmp_path, review.expectations(tmp_path)[1], row)
    monkeypatch.setattr(review, "_now", lambda: NOW)


def _summary(app, title="Historical estimate accuracy"):
    panel = next((n.proto.body for n in app.get("html") if title in n.proto.body), "")
    return [re.findall(r"<t[dh][^>]*>([^<]*)</t[dh]>", row)
            for row in re.findall("<tr>(.*?)</tr>", panel)][1:]


def test_signed_and_absolute_errors_include_losses_zeroes_and_offsetting_misses(tmp_path, monkeypatch):
    # Reported -12, 0 and 13 against -6, 0 and 10. A positive-only ratio would miss two quarters.
    _seed(tmp_path, monkeypatch, [FIRST, SECOND, ENTRY, FUTURE])
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert _summary(app) == [["FICT", "Net income", "Before", "3 of 3", ENTRY.end, "-1.00", "3.00", "1 / 1 / 1"]]
    assert "2025-03-31" in _text(app) and "2025-09-30" in _text(app)
    assert "Reported USD -12" in _text(app) and "Reported USD 0" in _text(app)
    assert "000000123425000003/report.htm" in _text(app)
    picker = next(item for item in app.selectbox if item.label == "Saved expectations")
    picker.select("FICT · 2025-09-30").run()
    assert not app.exception and not _summary(app)
    assert "Difference +3" in _text(app) and "Reported USD -12" not in _text(app)
    assert _path(tmp_path).read_bytes() == original


def test_definition_and_timing_stay_separate_and_unmatched_periods_stay_in_coverage(tmp_path, monkeypatch):
    rows = [FIRST, replace(FIRST, basis="Revenues", usd="90"), SECOND,
            replace(SECOND, basis="SalesRevenueNet", usd="100"), replace(ENTRY, basis="Revenues", usd="134"),
            replace(ENTRY, saved_at="2025-07-09T09:00:00Z"), replace(FUTURE, start="2025-10-01",
                end="2025-12-31", saved_at="2025-09-30T12:00:00Z")]
    _seed(tmp_path, monkeypatch, rows)
    snapshots = {KEY: _snapshot(_context())}
    app = _open(tmp_path, NOW.date(), snapshots)
    table = _summary(app)
    assert len(table) == 4
    assert ["FICT", "Net income", "Before", "2 of 3", SECOND.end, "-3.00", "3.00", "1 / 1 / 0"] in table
    assert ["FICT", "Net income", "During", "1 of 1", ENTRY.end, "+3.00", "3.00", "0 / 0 / 1"] in table
    assert ["FICT", "Revenue", "Before", "2 of 2", ENTRY.end, "+3.00", "7.00", "1 / 0 / 1"] in table
    assert ["FICT", "Revenue · net sales", "Before", "0 of 1", "—", "—", "—", "—"] in table
    assert "No matching dates and US GAAP figure" in _text(app) and "No matching direct 10-Q" in _text(app)
    for other in (OTHER, replace(FICT, sec_cik=OTHER.sec_cik)):
        assert not _summary(_open(tmp_path, NOW.date(), snapshots, (other,)))


def test_forecast_comparison_uses_only_paired_errors_and_a_public_prior_at_lock(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from test_holdings_earnings_review import _prior_year

    def view():
        from pathlib import Path
        import streamlit as st
        from src.holdings_expectations import render_expectations
        state = st.session_state
        state["hp-expectations"] = True
        render_expectations(st, (state.issuer,), state.snapshots, today=state.today, profile_key="local",
                            inventories=state.checks, incomplete=state.incomplete, project_root=Path(state.root))

    def amend(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing("2024-09-30", "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    sale = replace(ENTRY, basis="Revenues", usd="164", saved_at="2025-08-02T16:00:00Z")
    _seed(tmp_path, monkeypatch, [FIRST, SECOND, ENTRY, FUTURE, sale])
    original = _path(tmp_path).read_bytes()
    context = _context(_prior_year)
    app = AppTest.from_function(view, default_timeout=15)
    for k, v in dict(root=str(tmp_path), today=NOW.date(), issuer=FICT, snapshots={KEY: _snapshot(context)},
                     checks={KEY: context["filing_inventory"]}, incomplete=set()).items():
        app.session_state[k] = v
    app.run()
    assert not app.exception
    title = "My estimates versus last year"
    assert not _summary(app, title)
    app.checkbox(key="hp-estimate-baseline").check().run()
    assert not app.exception
    rows = _summary(app, title)
    assert ["FICT", "Net income", "Before", "1 of 3", "$3.00", "$4.00", "+$1.00", "1 / 0 / 0"] in rows
    assert ["FICT", "Revenue", "During", "1 of 1", "$34.00", "$30.00", "−$4.00", "0 / 0 / 1"] in rows
    assert any("000000123424000003/report.htm" in b.proto.url for b in app.get("link_button"))
    assert any("000000123425000003/report.htm" in b.proto.url for b in app.get("link_button"))
    app.session_state["checks"] = {KEY: _context(amend)["filing_inventory"]}
    app.run()
    assert not app.exception and all(r[3].startswith("0 of ") and r[4:] == ["—"] * 4 for r in _summary(app, title))
    assert len(_summary(app)) == 2
    app.session_state["incomplete"] = {KEY}
    app.session_state["checks"] = {KEY: context["filing_inventory"]}
    app.run()
    assert not app.exception and all(r[3].startswith("0 of ") for r in _summary(app, title))
    assert _path(tmp_path).read_bytes() == original


def test_revision_history_pairs_each_change_with_one_result_and_counts_unscored_links(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_research_outcome_review import _outcome

    _held(tmp_path)
    lesson = _outcome(ticker="FICT", profile_key="local")
    linked = dict(lesson_ref=lessons.lesson_reference(lesson), lesson_change="Recheck retention.")
    old = replace(FIRST, start="2024-01-01", end="2024-03-31", saved_at="2023-12-20T10:00:00Z")
    ctx = _context()
    source = ctx["filing_inventory"]["latest"]["quarterly"]["source_url"]
    prior = review.MatchedEstimate(old, Decimal("-9")), lesson, source
    monkeypatch.setattr(lessons, "_previous_lesson", lambda *args, **kwargs: prior)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    # Earlier errors of 9, 0 and 0 versus locked errors of 6, 0 and 3.
    rows = [replace(FIRST, **linked, before_lesson_usd="-3"), replace(SECOND, **linked, before_lesson_usd="0"),
            replace(ENTRY, **linked, before_lesson_usd="13"), replace(FUTURE, **linked, before_lesson_usd="8"),
            replace(ENTRY, **linked, basis="Revenues", usd="115"),
            replace(SECOND, **linked, basis="Revenues", usd="110", before_lesson_usd="130",
                    saved_at="2025-04-10T12:00:00Z"), old]
    rows[-2] = replace(rows[-2], lesson_ref="f" * 64)
    monkeypatch.setattr(review, "expectations", lambda root: (rows, None))
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(ctx)})
    app.session_state["inventories"] = {KEY: ctx["filing_inventory"]}
    title = "Forecast revisions after lessons"
    assert not _summary(app, title)
    app.checkbox(key="hp-estimate-revisions").check().run()
    assert not app.exception
    table = _summary(app, title)
    assert len(table) == 3
    assert ["FICT", "Net income", "Before", "3 of 3", "0", "0", "$3.00", "$3.00", "$0.00", "1 / 1 / 1"] in table
    assert ["FICT", "Revenue", "Before", "0 of 1", "1", "0", *(["—"] * 4)] in table
    assert ["FICT", "Revenue", "During", "0 of 1", "0", "1", *(["—"] * 4)] in table
    details = _summary(app, "Individual forecast revisions")
    assert len(details) == 3 and all(r[4] == old.end for r in details)
    assert details[0][-4:] == ["$13.00", "$10.00", "$13.00", "−$3.00"]
    app.session_state["incomplete"] = {KEY}
    app.run()
    assert not app.exception and all(row[3].startswith("0 of ") for row in _summary(app, title))
    assert not _summary(app, "Individual forecast revisions")
    next(w for w in app.selectbox if w.label == "Saved expectations").select("FICT · 2025-09-30").run()
    assert not app.exception and not _summary(app, title)
    assert not _path(tmp_path).exists()


def test_prior_year_baseline_needs_a_filing_before_the_lock_even_for_a_tie_or_loss():
    from decimal import Decimal
    from test_holdings_earnings_review import _prior_year

    context = _context(_prior_year)
    packet = context["filing_inventory"]
    def reference(entry):
        return review.prior_year_estimate_basis(FICT, [entry], _snapshot(context), packet, NOW)

    source = reference(ENTRY)
    assert source and source.figures[ENTRY.basis] == 17
    assert reference(replace(ENTRY, saved_at=source.accepted_at.isoformat())) is None
    assert reference(replace(ENTRY, basis="ProfitLoss")) is None
    assert review.MatchedEstimate(FIRST, Decimal("-10")).error_saved(Decimal("-14")) == 0
    assert review.MatchedEstimate(FIRST, Decimal("-10")).error_saved(Decimal("0")) == 6


def test_range_history_measures_misses_beyond_bounds_and_keeps_ineligible_quarters_visible(tmp_path, monkeypatch):
    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    entries = [replace(FIRST, low_usd="-9", high_usd="-4"),
               replace(FIRST, basis="Revenues", usd="90"),
               replace(SECOND, low_usd="-1", high_usd="0"),
               replace(SECOND, basis="SalesRevenueNet", usd="100", low_usd="90", high_usd="110"),
               replace(ENTRY, low_usd="8", high_usd="12"),
               replace(FUTURE, low_usd="0", high_usd="5"),
               replace(ENTRY, basis="Revenues", usd="130", low_usd="127", high_usd="131",
                       saved_at="2025-07-09T09:00:00Z")]
    _seed(tmp_path, monkeypatch, entries)
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    table = _summary(app, "My forecast ranges")
    assert len(table) == 3
    assert ["FICT", "Net income", "Before", "3 of 3", "1 / 1 / 1", "3.33", "2.00"] in table
    assert ["FICT", "Revenue", "During", "1 of 1", "0 / 1 / 0", "4.00", "—"] in table
    assert ["FICT", "Revenue · net sales", "Before", "0 of 1", "—", "—", "—"] in table
    app.session_state["snapshots"] = {KEY: _snapshot(_context(amend))}
    app.run()
    assert not app.exception
    assert ["FICT", "Net income", "Before", "2 of 3", "1 / 1 / 0", "3.00", "3.00"] in _summary(app, "My forecast ranges")
    assert _path(tmp_path).read_bytes() == original


def test_amendment_withdraws_the_latest_result_without_hiding_the_closed_estimate(tmp_path, monkeypatch):
    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    _seed(tmp_path, monkeypatch, [SECOND, ENTRY])
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert _summary(app)[0][3:6] == ["2 of 2", ENTRY.end, "+1.50"]
    app.session_state["snapshots"] = {KEY: _snapshot(_context(amend))}
    app.run()
    assert not app.exception and _summary(app)[0][3:6] == ["1 of 2", SECOND.end, "0.00"]
    assert "10-Q amendment requires review" in _text(app) and "Difference +3" not in _text(app)


@pytest.mark.parametrize("problem", ["amendment", "incomplete check", "broken save", "future observation",
                                     "wrong start", "issuer mismatch"])
def test_missing_and_conflicting_evidence_never_become_zero_errors(problem):
    def amend(facts, filings):
        filings.append(_filing(FIRST.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    entry, issuer, saved, inventory, when = FIRST, FICT, _snapshot(_context()), None, NOW
    if problem == "amendment":
        inventory = _context(amend)["filing_inventory"]
    elif problem == "broken save":
        saved["snapshot_sha256"] = "0" * 64
    elif problem == "future observation":
        when = NOW.replace(hour=0)
    elif problem == "wrong start":
        entry = replace(FIRST, start="2025-01-02")
    elif problem == "issuer mismatch":
        issuer = OTHER
    detail, gap = review._assessment(entry, issuer, saved, inventory, when, incomplete=problem == "incomplete check")
    assert detail and "Reported USD" not in detail and gap is None
