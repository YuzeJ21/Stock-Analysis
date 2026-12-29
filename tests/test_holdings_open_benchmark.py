"""Open quarterly calls grouped by exact fiscal dates and independently reviewed business links."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_estimate_benchmark as benchmark, holdings_hypothesis_store as store
from src import holdings_open_benchmark as open_sales
from src.holdings_drivers import _displayed_evidence
from src.holdings_profile import Position, PositionProfile
from test_holdings_business_review import _table, _widget
from test_holdings_completed_forecasts import _capture_dcf, _research, _stamp
from test_holdings_draft_benchmark import _saves, NOW, KEY
from test_holdings_drivers import _summary
from test_holdings_fundamentals import OTHER
from test_holdings_linked_shortfalls import _idea


def _data(monkeypatch):
    context, saves, prior = _saves(monkeypatch)
    second = OTHER.ticker, OTHER.sec_cik
    latest, inventory = _research(second, saves[0]["context"], NOW.isoformat())
    latest = _capture_dcf(latest["context"], .2)
    context["issuers"][second] = OTHER
    context["inventories"][second] = inventory
    context["checks"][second] = dict(context["checks"][KEY])
    context["coverage"][second] = "Checked"
    positions = tuple(Position(*k, 1) for k in (KEY, second, ("SAMP", "0000007755"), ("TEST", "0000008755")))
    profile = PositionProfile(positions, "2026-03-16", True, (), "test")
    lock = replace(prior, start="2026-01-01", end="2026-03-31", usd="114", saved_at="2026-03-18T15:00:00Z",
                   review_when="Below", review_usd="108.80", reason="Test demand.")
    other = replace(lock, ticker=second[0], sec_cik=second[1], usd="110", review_usd="109")
    return profile, context, {KEY: saves, second: [latest]}, [prior, lock, other]


def _app():
    import streamlit as st
    from src.holdings_estimate_benchmark import render

    profile, root, context, history, summaries = st.session_state.args
    render(st, profile, root, history, context, summaries=summaries)


def test_prelock_benchmark_needs_no_prior_guess_and_ignores_a_later_model(monkeypatch):
    profile, context, history, (prior, lock, other) = _data(monkeypatch)
    saves = history[KEY]
    later = _stamp(_capture_dcf(saves[0]["context"], .3), "2026-03-19T12:00:00Z")
    item = open_sales.compare(profile, [prior, lock], lock, context, {}, [later, *saves], at_lock=True)
    assert item.saved == saves[0]["saved_at"] and item.prior.entry == prior
    assert open_sales.Call(lock, item).trigger == "Quiet"
    assert open_sales.Call(replace(lock, review_when="Above", review_usd="108.79"), item).trigger == "Review"
    assert open_sales.Call(replace(lock, usd="108.8"), item).direction == "Equal"
    assert not open_sales.compare(profile, [], lock, context, {}, [later], at_lock=True)
    case = open_sales.compare(profile, [], other, context, {}, history[(other.ticker, other.sec_cik)], at_lock=True)
    assert case and case.mix == Decimal("108.80") and not case.prior
    assert open_sales.Call(other, case).repeated() == "Unknown"


def test_open_estimates_deduplicate_overlaps_and_renew_review_after_a_rule_change(tmp_path, monkeypatch):
    profile, context, history, entries = _data(monkeypatch)
    positions = profile.positions
    notes = {p.identity: _summary("Capital spending increased.") for p in positions}
    evidence = _displayed_evidence("Infrastructure spending across holdings", notes, notes)
    groups = (_idea(positions[:2], NOW-timedelta(days=370), evidence),
              _idea(positions[:3:2], NOW-timedelta(days=4), evidence))
    monkeypatch.setattr(store, "load_hypotheses", lambda _: (groups, "test"))
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    values = {p.ticker: Decimal(v) for p, v in zip(positions, (35, 25, 30, 10), strict=True)}
    monkeypatch.setattr(open_sales, "_prices", lambda *a: (values, "2026-03-19"))
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, context, history, notes
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Open forecasts").run()
    assert _table(app, open_sales.DETAIL)[0] == [
        "FICT", "Above", "$114.00", "$108.80", "At least $111.41", "Quiet", "After larger error"]
    assert _table(app, open_sales.TITLE)[0][2:5] == ["FICT, MOCK · 60.00%", "FICT · 35.00%", "FICT · 35.00%"]
    assert _table(app, open_sales.TITLE)[0][-1] == "SAMP, TEST · 40.00%"
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([g.saved_at for g in groups]).run()
    assert not _table(app, open_sales.TITLE)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    rows = _table(app, open_sales.TITLE)
    assert rows[0][4] == "FICT · 35.00%"
    assert rows[-2] == ["All selected once", "Above", "FICT, MOCK · 60.00%", "FICT · 35.00%",
                        "—", "FICT, MOCK · 60.00%", "SAMP · 30.00%"]
    entries[1] = replace(entries[1], review_usd="109")
    app.run()
    assert not _table(app, open_sales.TITLE)
    assert _table(app, open_sales.DETAIL)[0][-2] == "Review"
    monkeypatch.setattr(open_sales, "_prices", lambda *a: ({}, None))
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([]).run()
    assert _table(app, open_sales.TITLE)[0][2:4] == ["FICT, MOCK", "—"]


def test_second_quarter_requires_a_matched_first_quarter_public_before_the_lock(monkeypatch):
    import test_online_research_tools
    import test_reported_earnings
    from test_holdings_candidate_followthrough import _reported
    from test_holdings_completed_forecasts import _context

    profile, context, _, (_, entry, _) = _data(monkeypatch)
    now = datetime(2026, 5, 20, tzinfo=timezone.utc)
    saves = []
    def at_capture(facts, filings):
        _reported(facts, filings, (33,))
        if month == 3:
            filings.pop()
            for field in ("Revenues", "OperatingIncomeLoss"):
                facts[field]["units"]["USD"].pop()

    for month in (3, 5):
        for module in (test_online_research_tools, test_reported_earnings):
            monkeypatch.setattr(module, "NOW", datetime(2026, month, 10, tzinfo=timezone.utc))
        raw = _context(at_capture)
        saves.insert(0, _capture_dcf(raw, .2))
    _, inventory = _research(KEY, raw, now.isoformat())
    context["now"] = now
    context["inventories"][KEY] = inventory
    context["checks"][KEY]["filing_success_at"] = inventory["observed_at"]
    lock = replace(entry, start="2026-04-01", end="2026-06-30", saved_at="2026-05-17T00:00:00Z", usd="32")
    case = open_sales.compare(profile, [], lock, context, {}, saves, at_lock=True)
    assert case and case.mix == Decimal("32.64") and case.filed[0].period.end == "2026-03-31"
    early = replace(lock, saved_at="2026-04-27T00:00:00Z")
    assert not open_sales.compare(profile, [], early, context, {}, saves, at_lock=True)
