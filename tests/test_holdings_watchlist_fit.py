"""Compare an unheld research candidate without adding hypothetical positions."""
from dataclasses import replace
from datetime import datetime, time, timezone

from src import holdings_hypothesis_store as store, holdings_review_ui
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_drivers import _displayed_evidence
from src.holdings_profile import load_position_profile, save_positions
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_holdings_analytics import A, B, DAYS, TODAY, _check
from test_holdings_drivers import _summary
from test_holdings_review_ui import _DAYS, _NOW, _open, _section
from test_holdings_risk import C

pytest_plugins = ("test_holdings_review_ui",)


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
    for check in checks.values():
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
    checks[key]["price_status"] = "stale"
    assert not render() and any(summary in t.value for t in app.text)
    assert any("matching closes" in t.value for t in app.caption)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet
    notes[held[0]] = _summary("Capital spending fell.")
    assert not render() and not prompt() and not any(summary in w.value for w in app.text)
    notes[held[0]] = _summary("Capital spending grew.")
    save_positions("local", tracked, start.positions, project_root=tmp_path, as_of=_DAYS[0])
    assert not render() and not prompt()
    assert original == (journal.read_bytes(), store.load_hypotheses(tmp_path))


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
