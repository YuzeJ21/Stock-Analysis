"""Time-stamped synthetic evidence only. An earlier source date cannot backdate a later save."""
from dataclasses import replace
from datetime import date, datetime, timezone

from src import holdings_dated_review as dated, holdings_review_ui
from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_hurdle_store import save_hurdle
from src.holdings_profile import load_position_profile, save_positions
from src.research_thesis_journal import append_journal_entry
from test_holdings_business_review import _table, _widget
from test_holdings_business_store import READING, _outlook
from test_holdings_earnings_hurdle import private_hurdle as private_hurdle
from test_holdings_earnings_review import _prior_year
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_valuation_bridge import pair as pair
from test_holdings_valuation_memory import _note, _thesis
from test_holdings_watchlist_fit import _research


def test_business_review_reconstructs_each_date_before_selecting_revisions(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    profile = load_position_profile("local", tracked, project_root=tmp_path)
    save_positions("local", tracked, profile.positions, project_root=tmp_path, as_of=profile.as_of)
    checks[KEY].update(filing_success_at=_NOW.isoformat(), price_status="stale")
    original = _thesis("FICT")
    late = _note(original, "late", "2026-05-16T04:01:00Z", "Invoices were delayed.")
    revision = replace(original, entry_id="new", supersedes_entry_id=original.entry_id,
                       recorded_at="2026-06-01T18:00:00Z", summary="Volume growth depends on renewals.")
    path = notes_paths(CompanyNotesScope("local", *KEY), project_root=tmp_path).journal
    for row in (original, late, revision):
        append_journal_entry(path, row)
    before = path.read_bytes()
    capture, inv = _research(KEY, _context(_prior_year), _NOW.isoformat())

    def research(*args, history=None):
        history[KEY] = [capture]
        return {KEY: capture}, {KEY: inv}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    first = _outlook()
    second = replace(first, low="-30", published="2026-05-20", saved_at="2026-05-21T11:00:00Z")
    correction = replace(READING, amount="-18", saved_at="2026-05-16T04:00:00Z")
    monkeypatch.setattr(dated, "operating_evidence",
                        lambda *a, **kw: ((first, second), (READING, correction, replace(correction, sec_cik="0000005432",
                                                                                      amount="-999"))))
    monkeypatch.setattr(dated, "saved_hurdles", lambda *a: (_ for _ in ()).throw(AssertionError("price opt-in")))
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Compare two research dates").check().run()
    _widget(app.date_input, "Earlier review (ET)").set_value(date(2026, 5, 15))
    _widget(app.date_input, "Later review (ET)").set_value(date(2026, 5, 22)).run()
    rows = _table(app, "Investment review by date")
    reading = next(row for row in rows if row[0].startswith("Operating result"))
    assert reading[1:] == ["-13.5 USD millions", "-18 USD millions", "Corrected reading"]
    assert any(r[1].startswith("-20 to") and r[2].startswith("-30 to") and r[3] == "Revised target" for r in rows)
    assert any(r[1] == "—" and r[2] == late.summary for r in rows)
    assert all(revision.summary not in r for r in rows)
    _widget(app.date_input, "Later review (ET)").set_value(_NOW.date()).run()
    rows = _table(app, "Investment review by date")
    assert any(r[1] == original.summary and r[2] == revision.summary for r in rows)
    assert not any(late.summary in r for r in rows)
    assert any("2025-09-30" in r[2] for r in rows), [c.value for c in app.caption][-6:]
    assert path.read_bytes() == before
    archive = dated.Archive(saves=(capture,))
    early = dated.reconstruct(FICT, archive, datetime(2025, 11, 30, tzinfo=timezone.utc))
    assert not early.quarter and not early.snapshots


def test_valuation_uses_only_the_exact_archived_capture_and_never_skips_a_broken_plan(tmp_path, private_hurdle, pair):
    profile, clock, old, _ = private_hurdle
    issuer = pair[0]
    key = issuer.ticker, issuer.sec_cik
    plan = save_hurdle(tmp_path, profile.revision, None, None, key, old, (3, 0., 20., 25.))
    changed = replace(plan, saved_at="2025-11-21T02:00:00Z", low=18., snapshot_sha256="c"*64)
    archive = dated.Archive(plans=(plan, changed), saves=(old,))
    first = dated.reconstruct(issuer, archive, clock[0])
    second = dated.reconstruct(issuer, archive, _NOW)
    assert ("valuation", "price") in first.items and ("valuation", "eps") in first.items
    assert ("valuation", "price") not in second.items and ("valuation", "eps") not in second.items
    assert "18.00×" in second.items["valuation", "terms"].value and any("capture" in g for g in second.gaps)
