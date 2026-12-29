"""Synthetic submission dates, early closes, overlapping releases and coverage gaps."""
from src import holdings_review_ui
from src.holdings_adjusted_moves import adjusted_windows
from src.holdings_gap_filings import calendar
from src.online_filing_context import build_filing_inventory
from test_holdings_adjusted_moves import _sample
from test_holdings_beta import A, B
from test_holdings_business_review import _table, _widget
from test_holdings_gap_questions import _app
from test_holdings_review_ui import _NOW, portfolio as portfolio
from test_online_filing_context import _filing, _profile, _receipt


def _inventory(key, *events, stamp=_NOW.isoformat()):
    ticker, cik = key
    rows = [_filing(accession=f"{cik}-26-000001")]
    for i, (form, when, source) in enumerate(events, 2):
        rows.append(dict(_filing("2026-09-30", when[:10], f"{cik}-26-{i:06}", form),
                         acceptanceDateTime=when, primaryDocument=source))
    packet = dict(_profile(rows), cik=int(cik), tickers=[ticker])
    receipt = dict(_receipt(packet, f"https://data.sec.gov/submissions/CIK{cik}.json"), observed_at=stamp)
    checked = build_filing_inventory(receipt, ticker=ticker, expected_cik=cik, as_of=_NOW)
    assert checked["status"] == "inspection_only"
    return checked


def _classify(left, right, status="Checked"):
    window = adjusted_windows(*_sample(), now=_NOW)[0]["SPY"]
    inv = {A.identity: left, B.identity: right}
    checks = {k: dict(filing_status="checked", filing_success_at=r["observed_at"]) for k, r in inv.items()}
    return calendar(window, (A, B), inv, checks, {A.identity: "Checked", B.identity: status}, _NOW)


def test_distinct_sessions_span_start_of_window_and_exact_early_close_moves_to_monday():
    left = _inventory(A.identity, ("10-Q", "2026-11-10T12:00:00Z", "filing.htm"),
                      ("8-K", "2026-11-27T18:00:00Z", "update.htm"))
    right = _inventory(B.identity, ("8-K", "2026-11-27T17:59:59Z", "report.htm"),
                       ("8-K/A", "2026-11-30T13:00:00Z", "revision.htm"))
    buckets, events, issues = _classify(left, right)
    assert not issues and [r.first for r in events] == [-4, 8, 9, 9]
    assert buckets[0:2] == ("Following four", "Outside five closes")
    assert buckets[8:10] == ("First close", "First close")
    assert buckets[10:14] == ("Following four",)*4
    assert buckets[14] == "Outside five closes" and len(buckets) == 21
    assert all(r.source.startswith("https://www.sec.gov/") for r in events)


def test_uncertain_sessions_never_land_in_the_outside_group():
    left = _inventory(A.identity, ("10-Q", "2026-11-16T12:00:00Z", "filing.htm"))
    right = _inventory(B.identity, ("8-K", "2026-11-17T15:00:00Z", ""), stamp="2026-12-15T20:59:59Z")
    buckets, _, issues = _classify(left, right)
    assert issues and buckets[:6] == ("First close",)+("Unknown",)*5
    assert buckets[-2:] == ("Outside five closes", "Unknown")
    for rows in (_classify(left, right, "Comparison incomplete"),
                 _classify(left, _inventory(A.identity)), _classify(left, dict(right, packet_digest="a"*64))):
        assert rows[0] == ("First close",)+("Unknown",)*20
        assert rows[2]


def test_stress_test_rechecks_coverage_and_distinguishes_a_joint_gap_before_acceptance(
        tmp_path, portfolio, monkeypatch):
    app, profile, _ = _app(tmp_path, portfolio, monkeypatch)
    a, b = [p.identity for p in profile.positions[:2]]
    records = {a: _inventory(a, ("10-Q", "2026-11-16T21:00:00Z", "filing.htm")), b: _inventory(b)}
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **kw: ({}, records, set()))
    for key in records:
        portfolio[1][key].update(filing_success_at=_NOW.isoformat())
    _widget(app.checkbox, "Did the pair still fall short outside filing windows?").check().run()
    title = "Shortfalls around either company&#x27;s filings"
    assert [r[:4] for r in _table(app, title)] == [
        ["First close", "1", "1", "1"], ["Following four", "4", "0", "0"],
        ["Outside five closes", "16", "1", "1"], ["Unknown", "0", "0", "0"]]
    assert [r[1] for r in _table(app, "Filing context for joint gaps")] == ["Outside five closes", "First close"]
    portfolio[1][b]["filing_success_at"] = "2026-12-15T21:59:00Z"
    app.run()
    assert [r[1] for r in _table(app, title)] == ["1", "0", "0", "20"]
