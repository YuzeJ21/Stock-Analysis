"""From an unreported 10-Q to a verified comparison, without converting missing checks to pending."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

import test_online_research_tools
import test_reported_earnings
from streamlit.testing.v1 import AppTest

from src import holdings_reporting_window as window
from src.company_sec_online_preview import _utc_timestamp
from test_holdings_business_review import _table, _widget
from test_holdings_completed_forecasts import _context, _filing, _reports
from test_holdings_open_benchmark import _app, _data, _research, benchmark, KEY

NOW = datetime(2026, 5, 4, 18, tzinfo=timezone.utc)
PERIOD = "2026-01-01", "2026-03-31"


def _during_season(monkeypatch):
    profile, context, history, entries = _data(monkeypatch)
    context["now"] = NOW
    second = profile.positions[1].identity
    for module in (test_reported_earnings, test_online_research_tools):
        monkeypatch.setattr(module, "NOW", NOW-timedelta(hours=1))

    def capture(key, value):
        def reported(facts, filings):
            _reports(facts, filings)
            if value is None:
                return
            accession = "0000001234-26-000019"
            day = "2026-05-01" if key == KEY else "2026-05-04"
            for name, amount in (("Revenues", value), ("OperatingIncomeLoss", 8)):
                rows = facts[name]["units"]["USD"]
                rows.append(dict(rows[0], start=PERIOD[0], end=PERIOD[1], accn=accession, filed=day,
                                 fy=2026, val=amount))
            filings.append(_filing(PERIOD[1], day, accession, "10-Q"))

        latest, checked = _research(key, _context(reported), NOW.isoformat())
        history[key][:] = [latest, *[s for s in history[key] if s["context"].get("scenario")]]
        context["checks"][key]["filing_success_at"] = checked["observed_at"]
        context["inventories"][key] = checked

    capture(KEY, 117)
    capture(second, None)
    return profile, context, history, entries, capture


def test_pending_after_latest_acceptance_and_only_in_scope_of_earlier_links(monkeypatch):
    profile, context, history, entries, _ = _during_season(monkeypatch)
    results = window.readings(profile, entries, PERIOD, context, history, {})
    a, b = (p.identity for p in profile.positions[:2])
    assert results[a].status == "My estimate" and results[b].status == "Pending"
    members = {a: None, b: None}
    groups = window.classify(members, results)
    assert window.limits(groups) == "My estimate or tie"
    assert window.limits({**groups, "Pending": ["MOCK", "SAMP"]}) == "Either can lead"
    assert window.limits({**groups, "My estimate": ["FICT", "SAMP"]}) == "My estimate stays ahead"
    stale = dict(results)
    stale[b] = replace(results[b], stamp=results[a].stamp)
    assert window.classify(members, stale)["Unscored"] == ["MOCK"]
    members[a] = _utc_timestamp(entries[1].saved_at)
    assert window.classify(members, results)["Unscored"] == ["FICT"]
    context["checks"][b]["filing_comparison_incomplete"] = True
    assert b not in window.readings(profile, entries, PERIOD, context, history, {})


def test_pending_exact_ties_cannot_change_the_lead_but_rounded_ties_can(monkeypatch):
    profile, context, history, entries, _ = _during_season(monkeypatch)
    entries[-1] = replace(entries[-1], usd="108.80")
    results = window.readings(profile, entries, PERIOD, context, history, {})
    a, b = (p.identity for p in profile.positions[:2])
    members = {a: None, b: None}
    groups = window.classify(members, results)
    assert groups["Pending"] == ["MOCK"] and not groups["Tied"]
    assert window.limits(groups) == "My estimate stays ahead"
    assert window.limits(window.classify({b: None}, results)) == "Tied"
    nearer = replace(results[b].pending, mix=Fraction("108.801"))
    results[b] = replace(results[b], pending=nearer)
    assert window.limits(window.classify(members, results)) == "My estimate or tie"


def test_partial_portfolio_becomes_tied_when_second_report_arrives(tmp_path, monkeypatch):
    profile, context, history, entries, capture = _during_season(monkeypatch)
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    values = {p.ticker: Decimal(v) for p, v in zip(profile.positions, (35, 25, 30, 10), strict=True)}
    monkeypatch.setattr(window, "_prices", lambda *a: (values, "2026-05-01"))
    app = AppTest.from_function(_app, default_timeout=20)
    app.session_state.args = profile, tmp_path, context, history, {}
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Reporting window").run()
    assert _table(app, window.TITLE) == [["Portfolio", "FICT · 35.00%", "—", "—", "MOCK · 25.00%",
                                         "SAMP, TEST · 40.00%", "My estimate or tie"]]
    assert _table(app, window.DETAIL)[1][1:6] == ["Pending", "$110.00", "$108.80", "—", "At least $109.41"]
    _widget(app.selectbox, "Trace a reported or pending forecast").select("MOCK").run()
    assert any("Filing check" in t.value for t in app.text)
    capture(profile.positions[1].identity, 108)
    app.run()
    assert _table(app, window.DETAIL)[1][1:6] == ["Model mix", "$110.00", "$108.80", "$108.00", "−1.20 pp"]
    assert _table(app, window.TITLE)[0][1:] == ["FICT · 35.00%", "MOCK · 25.00%", "—", "—",
                                               "SAMP, TEST · 40.00%", "Tied"]
