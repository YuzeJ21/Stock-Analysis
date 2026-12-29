"""An annual improvement can depend on the assumption already embedded in the prior DCF."""
from dataclasses import replace
from fractions import Fraction

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_revision_learning as learning
from test_holdings_business_review import _table, _widget
from test_holdings_completed_forecasts import Position, PositionProfile, _app, _stamp, benchmark
from datetime import datetime, timezone

import test_online_research_tools
import test_reported_earnings
from src.online_research_tools import run_online_scenario
from test_online_research_tools import parameters
from test_holdings_completed_forecasts import KEY, _capture_dcf, _case, _context, _reports, completed_scores


def _quarter(monkeypatch, end, month, growth):
    def _as_known(facts, filings):
        _reports(facts, filings)
        filings[:] = [f for f in filings if f["reportDate"] <= end]
        for field in facts.values():
            for group in field["units"].values():
                group[:] = [r for r in group if r["end"] <= end]
                for row in group:
                    if row["form"] == "10-K":
                        row.update(filed="2025-03-01", accn="0000001234-25-000051", fy=2024)

    with monkeypatch.context() as sub:
        for module in (test_online_research_tools, test_reported_earnings):
            sub.setattr(module, "NOW", datetime(2025, month, 20, tzinfo=timezone.utc))
        context = _context(_as_known)
    result = run_online_scenario(context, parameters() | {"revenue_growth": growth})
    context.update(scenario=result, assumptions=result["assumptions"])
    return _capture_dcf(context)


def _path(monkeypatch):
    context, (current, _, original), entry = _case(monkeypatch)
    first = _quarter(monkeypatch, "2025-03-31", 5, .1)
    after = _quarter(monkeypatch, "2025-06-30", 8, .121)
    saves = [current, after, first, original]
    paths = {}
    rows, issue = completed_scores(KEY, [entry], saves, context, {}, "test", paths=paths)
    assert not issue
    return rows[0], paths[KEY], saves, context


def test_sign_flips_after_removing_known_sales_and_depends_on_baseline(monkeypatch):
    case = learning.assess(*_path(monkeypatch))
    assert case.annual_gain == Fraction("6.72") and case.actual == 230
    assert case.updated == Fraction("221.92") and case.known == 100 and case.quarter == 120
    assert case.gain(case.mix) == -Fraction("4.48") and case.gain(case.lock) == Fraction("5.72")
    assert case.verdict == "Depends on baseline"
    assert replace(case, new_target=case.annual).verdict == "Improved against both"
    assert replace(case, new_target=case.annual+15).verdict == "Worse against both"
    assert replace(case, lock=case.mix, new_target=case.prior_target+case.quarter-case.mix).verdict == "Tied against both"


def test_no_skipping_stale_receipts_missing_earlier_quarters_or_infeasible_locks(monkeypatch):
    score, path, saves, context = _path(monkeypatch)
    for index, reason in ((1, "does not verify"), (2, "every quarter")):
        altered = list(saves)
        altered[index] = _stamp(saves[-1], saves[index]["saved_at"])
        with pytest.raises(learning.Unverified, match=reason):
            learning.assess(score, path, altered, context)
    with pytest.raises(learning.Unverified, match="No subsequent"):
        learning.assess(score, path, [saves[0], *saves[2:]], context)
    with pytest.raises(learning.Unverified, match="cannot cover"):
        learning.assess(replace(score, entry=replace(score.entry, usd="500")), path, saves, context)
    with pytest.raises(learning.Unverified, match="outside"):
        learning.assess(score, (path[0][:-1], path[1]), saves, context)


def test_end_to_end_replay_and_explicit_local_challenge_use_only_visible_evidence(tmp_path, monkeypatch):
    score, _, saves, context = _path(monkeypatch)
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: ((score.entry,), "test"))
    calls = []

    def choose(first, second, observations):
        calls.append((first, second, observations))
        return "B", "timing"

    monkeypatch.setattr(local, "select_passage", choose)
    profile = PositionProfile((Position(*KEY, 1),), "2026-10-29", True, (), "test")
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, {KEY: saves}, context
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Latest completed 10-K").run()
    _widget(app.checkbox, learning.OPEN).check().run()
    assert not app.exception and _table(app, learning.TITLE) == [
        ["FICT · 2025-06-30", "+$6.72", "−$4.48", "+$5.72", "Depends on baseline"]]
    assert _table(app, learning.DETAIL)[2] == ["First later DCF", "$120.00", "$221.92", "−$8.08", "$8.08"]
    _widget(app.checkbox, learning.ASK).check().run()
    _widget(app.text_input, "My explanation for changing the forecast").input("Demand persisted.")
    _widget(app.text_input, "Competing explanation").input("Delivery timing shifted.").run()
    assert not calls
    _widget(app.button, "Ask this Mac about the revision").click().run()
    assert not app.exception and any("Question about remaining sales" in t.value for t in app.text)
    (first, second, evidence), = calls
    assert first == "Demand persisted." and second == "Delivery timing shifted."
    assert set(evidence) == {"A", "B"} and "$230.00" in evidence["B"][1]
    for _, line, ref in evidence.values():
        assert not ref and any(line in t.value for t in app.text)
    _widget(app.text_input, "Competing explanation").input("The sales mix changed.").run()
    assert not any("Question about remaining sales" in t.value for t in app.text) and len(calls) == 1
    assert _table(app, learning.TITLE)[0][2] == "−$4.48"
