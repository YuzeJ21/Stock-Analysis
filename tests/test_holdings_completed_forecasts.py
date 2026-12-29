"""A saved annual sales path, a quarterly lock, a revision and two independently accepted annual statements."""
from dataclasses import replace
from datetime import datetime, timezone

from streamlit.testing.v1 import AppTest

from src import holdings_estimate_benchmark as benchmark
from src.holdings_completed_forecasts import completed_scores
from src.holdings_expectations import Expectation
from src.holdings_profile import Position, PositionProfile
from src.online_research_tools import run_online_scenario
from test_holdings_business_review import _table
from test_holdings_candidate_history import _history, _context, _filing, FICT, KEY, _NOW
from test_holdings_dcf_outcomes import _stamp
from test_holdings_sales_progress import _capture_dcf
from test_holdings_watchlist_fit import _research
from test_online_research_tools import parameters
import test_online_research_tools
import test_reported_earnings


def _reports(facts, filings, *, original=False, correction=False, skip=False):
    annual = filings[0]
    _history(facts, filings, skip=skip)
    filings.append(_filing("2024-12-31", "2025-03-01", "0000001234-25-000051", "10-K"))
    rows = facts["Revenues"]["units"]["USD"]
    rows[6]["val"], rows[7]["val"] = 400, 450
    if correction:
        rows[1]["val"] += 1
    if not original:
        filings.append(annual)
        return
    filings[:] = [f for f in filings if f["reportDate"] <= "2024-12-31"]
    for field in facts.values():
        for group in field["units"].values():
            group[:] = [r for r in group if r["end"] <= "2024-12-31"]
            for row in group:
                if row["form"] == "10-K":
                    row.update(filed="2025-03-01", accn="0000001234-25-000051", fy=2024)


def _case(monkeypatch):
    with monkeypatch.context() as scoped:
        observed = datetime(2025, 3, 10, tzinfo=timezone.utc)
        for module in (test_online_research_tools, test_reported_earnings):
            scoped.setattr(module, "NOW", observed)
        before = _context(lambda f, i: _reports(f, i, original=True))
    original = _capture_dcf(before, .2)
    revision = run_online_scenario(before, parameters() | {"revenue_growth": .24})
    before.update(scenario=revision, assumptions=revision["assumptions"])
    revised = _stamp(_capture_dcf(before), "2025-09-01T00:00:00Z")
    current, inv = _research(KEY, _context(_reports), _NOW.isoformat())
    check = dict(filing_status="checked", filing_success_at=inv["observed_at"])
    context = dict(issuers={KEY: FICT}, checks={KEY: check}, coverage={KEY: "Checked"}, incomplete=set(),
                   inventories={KEY: inv}, now=_NOW)
    entry = Expectation(*KEY, "2025-04-01", "2025-06-30", "Revenues", "119", "2025-05-02T00:00:00Z")
    return context, [current, revised, original], entry


def _app():
    import streamlit as st
    from src.holdings_estimate_benchmark import render

    render(st, *st.session_state.args)


def test_switch_to_closed_year_uses_only_the_model_at_lock_and_traces_both_filings(tmp_path, monkeypatch):
    context, saves, entry = _case(monkeypatch)
    q4 = replace(entry, start="2025-10-01", end="2025-12-31", saved_at="2025-11-05T12:00:00Z")
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: ((entry, q4), ""))
    profile = PositionProfile((Position(*KEY, 1),), "2026-10-29", True, (), "test")
    app = AppTest.from_function(_app, default_timeout=15)
    app.session_state["args"] = profile, tmp_path, {KEY: saves}, context
    app.run()
    assert not app.exception and not _table(app, benchmark.TITLE)
    app.radio(key="hp-benchmark-year").set_value("Latest completed 10-K").run()
    assert not app.exception
    assert _table(app, benchmark.TITLE) == [
        ["FICT · 2025-06-30", "$120.00", "$119.00", "$108.80", "My estimate", "+10.20 pp", "Model mix"]]
    assert _table(app, "Sales forecast comparison by holding") == [["FICT", "1", "1", "0", "0", "1", "1"]]
    assert any("at or after the filing" in c.value for c in app.caption)
    assert {b.label for b in app.get("link_button")} == {
        "Annual sales base · 2024-12-31", "Closing 10-K · 2025-12-31", "10-Q · 2024-06-30", "10-Q · 2025-06-30"}
    context["checks"][KEY]["filing_comparison_incomplete"] = True
    app.run()
    assert not app.exception and not _table(app, benchmark.TITLE)


def test_single_model_is_enough_but_a_late_model_or_unverified_quarter_cannot_score(monkeypatch):
    context, (current, later, first), entry = _case(monkeypatch)

    def result(*versions, lock=entry):
        return completed_scores(KEY, [lock], versions, context, {}, "test")

    rows, issue = result(current, first)
    assert not issue and len(rows) == 1 and rows[0].revised is None
    assert not result(current, later)[0]
    assert not result(current, first, lock=replace(entry, saved_at=first["saved_at"]))[0]
    assert not result(current, _stamp(first, entry.saved_at))[0]
    assert not result(current, first, lock=replace(entry, sec_cik="0000005555"))[0]
    assert not result(current, first, lock=replace(entry, basis="SalesRevenueNet"))[0]
    other, _ = _research(KEY, _context(lambda f, i: _reports(f, i, correction=True)), _NOW.isoformat())
    later_save = "2026-10-31T00:00:00Z"
    rows, issue = result(_stamp(current, later_save), other, first)
    assert not rows and "10-Q" in issue
    missing, _ = _research(KEY, _context(lambda f, i: _reports(f, i, skip=True)), _NOW.isoformat())
    rows, issue = result(_stamp(missing, later_save), current, first)
    assert not rows and "10-Q" in issue


def test_alternate_document_path_cannot_hide_a_conflict_on_the_same_quarterly_accession(monkeypatch):
    context, (current, _, first), entry = _case(monkeypatch)

    def check(correction):
        def changed(facts, filings):
            _reports(facts, filings, correction=correction)
            for filing in filings:
                if filing["reportDate"] == entry.end:
                    filing["primaryDocument"] = "other.htm"

        copy, _ = _research(KEY, _context(changed), _NOW.isoformat())
        saves = [_stamp(current, "2026-10-31T00:00:00Z"), copy, first]
        return completed_scores(KEY, [entry], saves, context, {}, "test")

    assert check(False)[0]
    rows, issue = check(True)
    assert not rows and "10-Q" in issue
