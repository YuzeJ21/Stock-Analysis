"""Compare an unheld research candidate without adding hypothetical positions."""
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone
import json
from copy import deepcopy

from src import holdings_hypothesis_store as store, holdings_review_ui
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_drivers import _displayed_evidence
from src.holdings_profile import load_position_profile, save_positions
from src.online_research_context_store import _snapshot
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_holdings_analytics import A, B, DAYS, TODAY, _check
from test_holdings_drivers import _summary
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section
from test_holdings_risk import C
from test_online_research_tools import reseal_inventory
from test_verified_workbench_evidence import _other_issuer

pytest_plugins = ("test_holdings_review_ui",)


def _research(issuer, context, stamp):
    from src.online_research_context_store import _digest

    context = _other_issuer(context, *issuer)
    snapshot = _snapshot(context)
    snapshot["saved_at"] = context["observed_at"]
    del snapshot["snapshot_sha256"]
    snapshot["snapshot_sha256"] = _digest(snapshot)
    inv = context["filing_inventory"]
    checked = reseal_inventory(json.loads(json.dumps(inv).replace(inv["observed_at"], stamp)))
    return snapshot, checked


def test_compare_unheld_company_with_current_saved_links_then_change_sheet(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    sheet = save_positions("local", tracked, start.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    held = [p.identity for p in sheet.positions]
    candidate = start.positions[-1]
    key = candidate.identity
    summary = "Capacity limits could reduce bookings. <b>Owner assumption</b>"
    journal = notes_paths(CompanyNotesScope("local", *key), project_root=tmp_path).journal
    thesis = replace(entry("local", key[0]), summary=summary, recorded_at="2026-11-01T12:00:00Z",
                     effective_at="2026-11-01T12:00:00Z")
    append_journal_entry(journal, thesis)
    challenge = replace(thesis, entry_id="watch-conflict", entry_type="evidence", evidence_direction="conflicting",
                        summary="Bookings fell despite higher capacity.", source="Issuer release",
                        source_ref="Table 2", source_published_at="2026-11-09T12:00:00Z",
                        recorded_at="2026-11-10T12:00:00Z")
    append_journal_entry(journal, challenge)
    notes = {held[0]: _summary("Capital spending grew."), held[1]: _summary("Data center demand grew.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = "Infrastructure spending across holdings"
    evidence = _displayed_evidence(question, held, notes)
    links = tuple(store.HypothesisLink(*k, "Capacity is constrained.", "Bookings recover.", evidence[k])
                  for k in held[:2])
    monkeypatch.setattr(store, "_now", lambda: _NOW)
    store.save_hypothesis(tmp_path, question, "Supply eases.", links, profile_revision=sheet.revision, revision=None)
    original = journal.read_bytes(), store.load_hypotheses(tmp_path)
    stamp = (_NOW - timedelta(minutes=30)).isoformat()
    loaded = []
    records = {k: _research(k, _context(), stamp) for k in (key, held[0])}
    retained = {}

    def research(warn, issuers, scope, *, history=None):
        wanted = {(c.ticker, c.sec_cik) for c in issuers}
        loaded.extend(wanted)
        if history is not None:
            history.update({k: [records[k][0], retained[k]] for k in wanted if k in retained})
        return ({k: s for k, (s, _) in records.items() if k in wanted},
                {k: i for k, (_, i) in records.items() if k in wanted}, set())

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    for check in checks.values():
        check["filing_success_at"] = stamp
        bars = [(d, 100 + 5 * (n % 2)) for n, d in enumerate(_DAYS)]
        check.update(last_split=None, closes=bars, close=bars[-1][1])
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception
        return "".join(h.proto.body for h in app.get("html") if "Watchlist co-movement" in h.proto.body)

    def prompt():
        return next((s for s in app.selectbox if s.label == "Unheld company to compare"), None)

    assert not render() and not any(summary in w.value for w in app.text)
    assert key not in loaded
    assert prompt().options == ["TEST"]
    prompt().select(key)
    table = render()
    assert all(t in table for t in ("FICT", "MOCK", "1.00", "10 of 21"))
    assert "SAMP" not in table and "TEST / TEST" not in table
    assert any(summary in t.value for t in app.text) and not any(summary in t.value for t in app.markdown)
    assert any("bookings" in t.value and "capacity" in t.value for t in app.text)
    assert any("Supply eases." in t.value for t in app.text)
    assert any(challenge.summary in t.value and "Issuer release" in t.value and "Table 2" in t.value
               and "2026-11-09" in t.value for t in app.text)
    assert any("10 of 10" in t.value for t in app.caption)

    def stress():
        return "".join(h.proto.body for h in app.get("html") if "Candidate on shared down days" in h.proto.body)

    assert all(s in stress() for s in ("All linked holdings fell", "10 of 21", "10 of 10", "−4.76%", "+5.00%",
                                       "Earlier 10", "Latest 10"))
    assert {b.proto.url for b in app.get("link_button") if b.label.endswith("· Price source")} == {
        checks[k]["price_url"] for k in (key, *held[:2])}
    details, = [h.proto.body for h in app.get("html") if "Shared decline sessions" in h.proto.body]
    assert all(t in details for t in ("TEST", "FICT", "MOCK")) and "SAMP" not in details
    assert details.count("<tr>") == 11

    def fundamentals():
        return "".join(h.proto.body for h in app.get("html") if "Watchlist business changes" in h.proto.body)

    assert key in loaded
    assert all(t in fundamentals() for t in ("TEST", "FICT", "MOCK", "2025-12-31", "+25.00%", "+17.50 pp"))
    assert "SAMP" not in fundamentals() and fundamentals().count("+25.00%") == 2
    assert any("before your latest thesis or review" in w.value for w in app.caption)
    assert any(w.proto.url.endswith("/report.htm") and "TEST" in w.proto.label for w in app.get("link_button"))
    next(s for s in app.selectbox if s.label == "Saved assumption to test").select(1)
    assert not render() and "FICT" not in fundamentals() and "TEST" in fundamentals()
    assert not stress()
    assert not any("Supply eases." in t.value for t in app.text)
    next(s for s in app.selectbox if s.label == "Saved assumption to test").select(0)
    assert render() and "FICT" in fundamentals()
    checks[key]["price_status"] = "stale"
    assert not render() and any(summary in t.value for t in app.text)
    assert not stress()
    assert not any(b.label.endswith("· Price source") for b in app.get("link_button"))
    assert any("matching closes" in t.value for t in app.caption)
    assert "+25.00%" in fundamentals()
    conflicting = _context()
    latest = next(p for p in conflicting["business_trend"]["periods"] if p["period_end"] == "2025-12-31")
    latest["fields"]["revenue"]["value"] += 1
    retained[held[0]] = _research(held[0], conflicting, stamp)[0]
    assert not render() and fundamentals().count("+25.00%") == 1
    retained[key] = _research(key, conflicting, stamp)[0]
    assert not render() and not fundamentals()
    assert any("conflicting revenue" in c.value for c in app.caption)
    retained.clear()
    checks[key]["filing_success_at"] = _NOW.isoformat()
    assert not render() and not fundamentals()
    assert any("TEST" in w.value and "filing check" in w.value for w in app.caption)
    checks[key]["filing_success_at"] = stamp
    records[key] = records[held[0]]
    assert not render() and not fundamentals()
    assert any(summary in t.value for t in app.text)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet
    notes[held[0]] = _summary("Capital spending fell.")
    assert not render() and prompt().value is None and not any(summary in w.value for w in app.text)
    assert not any("Supply eases." in t.value for t in app.text)
    notes[held[0]] = _summary("Capital spending grew.")
    save_positions("local", tracked, start.positions, project_root=tmp_path, as_of=_DAYS[0])
    assert not render() and not prompt()
    assert original == (journal.read_bytes(), store.load_hypotheses(tmp_path))


def test_review_candidate_without_saved_dependencies_or_operating_notes(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    key, other = (p.identity for p in start.positions[2:])
    stamp = _NOW.isoformat()
    snapshot, inventory = _research(key, _context(), stamp)
    checks[key]["filing_success_at"] = stamp

    def research(warn, issuers, scope, *, history=None):
        if [(i.ticker, i.sec_cik) for i in issuers] == [key]:
            return {key: snapshot}, {key: inventory}, set()
        return {}, {}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    app = _open(tmp_path)
    _section(app, "Financials")

    def render():
        app.session_state["hp-drivers"] = True
        app.run()
        assert not app.exception and not any(s.label == "Saved assumption to test" for s in app.selectbox)
        return next(s for s in app.selectbox if s.label == "Unheld company to compare")

    render().select(key)
    prompt = render()
    assert prompt.options == [key[0], other[0]]
    assert any("Watchlist business changes" in h.proto.body and "+25.00%" in h.proto.body for h in app.get("html"))
    assert any("Cash after investment" in h.proto.body and "+12.00 pp" in h.proto.body for h in app.get("html"))
    assert any(b.label == f"Open {key[0]} research notes" for b in app.button)
    assert not any("Watchlist co-movement" in h.proto.body for h in app.get("html"))
    prompt.select(other)
    render()
    assert not any("Watchlist business changes" in h.proto.body for h in app.get("html"))
    assert not any("Cash after investment" in h.proto.body for h in app.get("html"))
    assert any(other[0] in c.value and "filing check" in c.value for c in app.caption)
    assert store.load_hypotheses(tmp_path) == ((), None)
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile


def test_disputed_prior_sales_and_current_margins_are_withheld_independently():
    from src.holdings_watchlist_fit import latest_statement
    from test_holdings_fundamentals import FICT, KEY

    stamp = _NOW.isoformat()
    context = _context()
    saved, checked = _research(KEY, context, stamp)
    check = dict(filing_status="checked", filing_success_at=stamp)

    def compare(end, field):
        changed = deepcopy(context)
        period = next(p for p in changed["business_trend"]["periods"] if p["period_end"] == end)
        period["fields"][field]["value"] += 1
        other, _ = _research(KEY, changed, stamp)
        result, _ = latest_statement(FICT, saved, checked, check, "Checked", _NOW, history=[saved, other])
        return result[0]

    period = compare("2024-12-31", "revenue")
    assert period.revenue == 150 and period.revenue_yoy_pct is None and period.prior_source is None
    assert period.operating_margin_pct and period.prior_operating_margin_pct is None
    period = compare("2025-12-31", "operating_income")
    assert period.revenue_yoy_pct == 25 and period.operating_margin_pct is None
    assert period.prior_operating_margin_pct is None
    period = compare("2024-12-31", "operating_income")
    assert period.revenue_yoy_pct == 25 and period.operating_margin_pct and period.prior_operating_margin_pct is None
    assert period.cash_bridge is not None
    for field in ("cash_from_operations", "capital_expenditures"):
        for end in ("2024-12-31", "2025-12-31"):
            period = compare(end, field)
            assert period.cash_bridge is None and period.revenue_yoy_pct == 25
    for field in ("revenue", "cash_from_operations", "capital_expenditures", "operating_income"):
        period = compare("2023-12-31", field)
        assert period.cash_bridge and not period.cash_bridge.earlier
        assert period.prior_operating_margin_pct and period.revenue_yoy_pct == 25


def test_watchlist_preserves_independent_figures_but_never_falls_back_to_a_stale_quarter():
    from src.holdings_watchlist_fit import latest_statement
    from test_holdings_fundamentals import FICT, KEY, _amended
    from test_online_filing_context import _filing

    def prior_change(facts, filings):
        filings.append(_filing("2024-12-31", "2026-05-01", "0000001234-26-000038", "10-K/A"))

    def newer(facts, filings):
        filings.append(_filing("2026-03-31", "2026-05-01", "0000001234-26-000038", "10-Q"))

    stamp = _NOW.isoformat()
    saved, checked = _research(KEY, _context(), stamp)
    check = dict(filing_status="checked", filing_success_at=stamp)

    def result(packet, status="Checked"):
        return latest_statement(FICT, saved, packet, check, status, _NOW)[0]

    assert result(checked)[0].form == "10-K"
    assert not result(checked, "Over 24h old")
    assert not result(_research(KEY, _context(_amended), stamp)[1])
    assert not result(_research(KEY, _context(newer), stamp)[1])
    period, _ = result(_research(KEY, _context(prior_change), stamp)[1])
    assert period.revenue == 150 and period.revenue_yoy_pct is None
    assert period.prior_operating_margin_pct is None and not period.prior_source
    assert period.cash_bridge is None
    check["filing_comparison_incomplete"] = True
    assert not result(checked)


def test_held_thesis_uses_only_current_revision_and_dates_conflicting_evidence(tmp_path, portfolio):
    issuer = portfolio[0][0]
    path = notes_paths(CompanyNotesScope("local", issuer.ticker, issuer.sec_cik), project_root=tmp_path).journal
    thesis = entry("local", issuer.ticker)
    old = replace(thesis, entry_id="old", entry_type="evidence", evidence_direction="supporting",
                  summary="Old product claim.", source="Release", source_ref="Prior", recorded_at="2026-11-09T12:00:00Z",
                  source_published_at="2026-11-09T10:00:00Z")
    revised = replace(thesis, entry_id="next", summary="Watch cash collection.", supersedes_entry_id=thesis.entry_id,
                      recorded_at="2026-11-10T12:00:00Z")
    condition = replace(old, entry_id="condition", entry_type="invalidation", evidence_direction="",
                        recorded_at="2026-11-11T12:00:00Z", summary="Collection days rise.")
    decision = replace(thesis, entry_id="decision", entry_type="review", evidence_direction="requires_review",
                       recorded_at="2026-11-12T12:00:00Z", summary="Waiting for the next filing.")
    new = replace(old, entry_id="new", recorded_at="2026-11-14T12:00:00Z", evidence_direction="conflicting",
                  source_ref="Cash flows", summary="Receivables grew faster than sales.")
    future = replace(old, entry_id="future", recorded_at="2027-01-05T12:00:00Z", summary="Future evidence.")
    other = replace(old, entry_id="unrelated", thesis_id="unrelated", recorded_at="2026-11-17T12:00:00Z",
                    summary="Unrelated test.")
    for item in (thesis, old, revised, condition, decision, new, other, future):
        append_journal_entry(path, item)
    original = path.read_bytes()
    app = _open(tmp_path)
    _section(app, "Thesis")
    texts = "\n".join(t.value for t in app.text)
    assert all(t in texts for t in (revised.summary, new.summary, condition.summary, decision.summary,
                                     "Recorded after review", "Cash flows"))
    assert not any(row.summary in texts for row in (old, other, future))
    assert original == path.read_bytes()


def test_watchlist_down_days_separate_the_two_windows_and_never_count_flat_closes_as_falls():
    from src.holdings_watchlist_fit import _paths, _shared_sessions, _window_row

    now = datetime.combine(TODAY, time(22), timezone.utc)
    names = (A, B, C)
    # The first close-to-close move and just two of the last ten are shared declines.
    candidate = [100, 110] + [110] * 10 + [99, 99, 99, 99, 99, 99, 99, 99, 99, 99]
    one = list(range(200, 178, -1))
    two = [80, 79] + [79] * 10 + [78, 77] + [77] * 8

    def sessions(prices):
        checks = {p.identity: dict(_check(p, list(zip(DAYS, path, strict=True))), last_split=None)
                  for p, path in zip(names, prices, strict=True)}
        paths = _paths(A, (B, C), checks, DAYS[0], now)
        return _shared_sessions(paths, A.ticker)

    days = sessions((candidate, one, two))
    assert len(days) == 21
    assert _window_row("Full", days)[1:4] == ("3 of 21", "1 of 3", "0.00%")
    assert _window_row("Earlier", days[-20:-10])[1:] == ("0 of 10", "—", "—", "0.00%", "—")
    assert _window_row("Latest", days[-10:])[1:] == ("2 of 10", "1 of 2", "−5.00%", "0.00%", "−10.00%")
    assert _window_row("Full", sessions((candidate, one, one)))[4] == "—"
    assert _window_row("Full", sessions((candidate, one, [100] * 22)))[1:3] == ("0 of 21", "—")


def test_candidate_price_comparison_withholds_gaps_splits_and_different_dates():
    from src.holdings_watchlist_fit import _paths

    now = datetime.combine(TODAY, time(22), timezone.utc)
    bars = list(zip(DAYS, [100, 110] * 11))
    checks = {p.identity: dict(_check(p, bars), last_split=None) for p in (A, B, C)}
    assert _paths(A, (B, C), checks, DAYS[0], now)
    for change in (dict(closes=bars[:5] + bars[6:]), dict(last_split=DAYS[4]), dict(price_status="stale"),
                   dict(close_date=DAYS[-2], closes=bars[:-1], close=100), dict(price_url=checks[B.identity]["price_url"])):
        bad = dict(checks)
        bad[A.identity] = dict(checks[A.identity], **change)
        assert not _paths(A, (B, C), bad, DAYS[0], now)
    del checks[C.identity]
    assert not _paths(A, (B, C), checks, DAYS[0], now)
