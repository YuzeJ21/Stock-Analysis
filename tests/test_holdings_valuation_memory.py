"""Synthetic journal chronology alongside verified private EPS scenarios."""
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from streamlit.testing.v1 import AppTest

from src.company_research_notes import CompanyNotesScope, notes_paths
from src.holdings_hurdle_store import save_hurdle, saved_hurdles
from src.research_thesis_journal import append_journal_entry
from test_company_research_notes import entry
from test_holdings_earnings_hurdle import _app, private_hurdle as private_hurdle
from test_holdings_pe_alerts import _inputs
from test_holdings_valuation import PEER_NOW
from test_holdings_valuation_bridge import pair as pair


def _thesis(ticker):
    return replace(entry("local", ticker), summary="Unit economics improve.", recorded_at="2025-08-01T12:00:00Z",
                   effective_at="2025-08-01T12:00:00Z")


def _note(thesis, ident, stamp, text, kind="evidence"):
    return replace(thesis, entry_id=ident, entry_type=kind, recorded_at=stamp, summary=text, supersedes_entry_id="",
                   source="Earlier release", source_ref="Chart <b>4</b>", source_published_at="2025-08-10T12:00:00Z",
                   evidence_direction="conflicting" if kind == "evidence" else "")


def test_valuation_replay_separates_recording_publication_and_revision_without_writing(
        tmp_path, private_hurdle, pair, monkeypatch):
    from src import verified_workbench_evidence

    profile, clock, old, capture = private_hurdle
    issuer, _, newer = pair
    key = issuer.ticker, issuer.sec_cik
    record = save_hurdle(tmp_path, profile.revision, None, None, key, old, (3, 0., 20., 25.))
    path = notes_paths(CompanyNotesScope("local", *key), project_root=tmp_path).journal
    thesis = _thesis(issuer.ticker)
    revision = replace(thesis, entry_id="changed", supersedes_entry_id=thesis.entry_id,
                       recorded_at="2025-12-01T12:00:00Z", summary="Growth now depends on volume.")
    for item in (
        thesis, _note(thesis, "test", "2025-09-10T12:00:00Z", "Revisit if operating margin falls YoY.", "invalidation"),
        _note(thesis, "early", "2025-10-30T20:00:00-04:00", "Discounting started."),
        _note(thesis, "late", "2025-10-30T23:01:00-04:00", "Discounts spread to renewals."),
        revision, _note(revision, "other", "2025-12-12T11:00:00Z", "Different revision."),
    ):
        append_journal_entry(path, item)
    clock[0] = PEER_NOW
    data = dict(_inputs((issuer, newer)), saves=[capture(newer), old])
    original = path.read_bytes(), saved_hurdles(tmp_path)
    app = AppTest.from_function(_app, default_timeout=15)
    for name, value in dict(data=data, root=tmp_path, profile=profile, now=PEER_NOW, coverage="Checked").items():
        app.session_state[name] = value

    def text():
        app.run()
        assert not app.exception
        return "\n".join(w.value for w in app.text)

    assert thesis.summary not in text()
    next(w for w in app.checkbox if w.label == "Compare with my thesis history").check()
    displayed = text()
    assert displayed.index(thesis.summary) < displayed.index("Discounting started.") < displayed.index(
        "Discounts spread to renewals.") < displayed.index(revision.summary)
    assert "Different revision." not in displayed and "Revisit if operating margin falls YoY." in displayed
    assert "Chart <b>4</b>" in displayed and not any("Chart <b>" in m.value for m in app.markdown)
    assert any("published earlier" in c.value for c in app.caption)
    assert record.saved_at in " ".join(c.value for c in app.caption)
    assert (path.read_bytes(), saved_hurdles(tmp_path)) == original
    save_hurdle(tmp_path, profile.revision, None, original[1][1], key, data["saves"][0], (2, 5., 20., 25.))
    assert thesis.summary not in text()
    next(w for w in app.checkbox if w.label == "Compare with my thesis history").check()
    current = text()
    assert revision.summary in current and "Different revision." in current
    assert thesis.summary not in current and "Discounts spread" not in current
    next(w for w in app.selectbox if w.label == "My saved assumptions").select(1)
    switched = text()
    assert revision.summary not in switched and thesis.summary not in switched
    next(w for w in app.checkbox if w.label == "Compare with my thesis history").check()
    assert "Discounts spread to renewals." in text()
    monkeypatch.setattr(verified_workbench_evidence, "_private_evidence_available", lambda: False)
    assert thesis.summary not in text()
    assert not any(w.label == "Compare with my thesis history" for w in app.checkbox)
    assert any("Original earnings requirement" in w.proto.body for w in app.get("html"))


def test_valuation_uses_only_unchanged_conditions_and_checked_later_quarters(tmp_path, private_hurdle, pair):
    from test_holdings_fundamentals import _context
    from test_holdings_post_earnings import _after_close
    from test_holdings_watchlist_fit import _research

    def quarters(facts, filings):
        _after_close(facts, filings)
        filings[:] = [row for row in filings if row["form"] == "10-Q"]

    profile, clock, old, _ = private_hurdle
    issuer, _, newer = pair
    key = issuer.ticker, issuer.sec_cik
    record = save_hurdle(tmp_path, profile.revision, None, None, key, old, (3, 0., 20., 25.))
    path = notes_paths(CompanyNotesScope("local", *key), project_root=tmp_path).journal
    thesis = _thesis(issuer.ticker)
    test = _note(thesis, "test", "2025-08-12T00:00:00Z", "Revisit if revenue rises YoY.", "invalidation")
    append_journal_entry(path, thesis)
    append_journal_entry(path, test)
    clock[0] = PEER_NOW
    latest, inventory = _research(key, _context(quarters), PEER_NOW.isoformat())
    data = dict(_inputs((issuer, newer)), saves=[latest, old], inventory=inventory)
    data["check"].update(filing_success_at=inventory["observed_at"], price_status="stale")
    app = AppTest.from_function(_app, default_timeout=15)
    for name, value in dict(data=data, root=tmp_path, profile=profile, now=PEER_NOW, coverage="Checked").items():
        app.session_state[name] = value
    app.run()
    next(w for w in app.checkbox if w.label == "Compare with my thesis history").check()

    def links():
        app.run()
        assert not app.exception
        return [b.proto.url for b in app.get("link_button") if "Thesis 10-Q" in b.proto.label]

    assert len(links()) == 2
    assert any("Revenue rose YoY" in t.value and "Same direction" in t.value for t in app.text)
    assert any("2025-11-03" in c.value and "after" in c.value for c in app.caption)
    assert not any("Change since saving" in t.proto.body for t in app.get("html"))
    app.session_state.coverage = "Over 24h old"
    assert not links() and any(thesis.summary in t.value for t in app.text)
    app.session_state.coverage = "Checked"
    clock[0] = datetime(2025, 11, 3, 22, 11, tzinfo=timezone.utc)
    save_hurdle(tmp_path, profile.revision, None, saved_hurdles(tmp_path)[1], key, old, (3, 5., 20., 25.))
    clock[0] = PEER_NOW
    app.run()
    next(w for w in app.checkbox if w.label == "Compare with my thesis history").check()
    assert not links()
    next(w for w in app.selectbox if w.label == "My saved assumptions").select(1).run()
    next(w for w in app.checkbox if w.label == "Compare with my thesis history").check()
    assert len(links()) == 2
    append_journal_entry(path, replace(thesis, entry_id="review", entry_type="review",
                                       evidence_direction="requires_review", recorded_at="2025-11-05T00:00:00Z",
                                       summary="Recheck the segment contribution."))
    assert not links() and any("Recheck the segment contribution." in t.value for t in app.text)
    append_journal_entry(path, replace(test, entry_id="changed", recorded_at="2025-11-06T00:00:00Z",
                                       summary="Revisit if revenue falls YoY."))
    assert not links() and any("condition changed" in c.value for c in app.caption)
    assert saved_hurdles(tmp_path)[0][0] == record


def test_conflict_price_test_excludes_draft_edits_and_clears_on_review(tmp_path, private_hurdle, pair):
    from test_holdings_risk_mix import _weight_rows

    profile, clock, old, capture = private_hurdle
    issuer, _, current = pair
    key = issuer.ticker, issuer.sec_cik
    save_hurdle(tmp_path, profile.revision, None, None, key, old, (3, 0., 20., 25.))
    journal = notes_paths(CompanyNotesScope("local", *key), project_root=tmp_path).journal
    thesis = _thesis(issuer.ticker)
    append_journal_entry(journal, thesis)
    append_journal_entry(journal, _note(thesis, "late", "2026-08-12T12:00:00Z", "Higher renewal costs."))
    clock[0] = PEER_NOW
    data = dict(_inputs((issuer, current)), saves=[capture(current), old])
    app = AppTest.from_function(_app, default_timeout=15)
    for name, value in dict(data=data, root=tmp_path, profile=profile, now=PEER_NOW, coverage="Checked").items():
        app.session_state[name] = value

    def compare():
        app.run()
        assert not app.exception
        return _weight_rows("".join(n.proto.body for n in app.get("html")), "Thesis challenges and required growth")

    assert not compare()
    next(w for w in app.checkbox if w.label == "Compare with my thesis history").check()
    rows = compare()
    assert rows == [["20.00×", "−7.72 pp", "+14.75 pp", "Only at latest price"],
                    ["25.00×", "−10.56 pp", "+9.54 pp", "Only at latest price"]]
    assert any("2026-08-12" in c.value and "2026-10-30" in c.value for c in app.caption)
    for widget in app.number_input:
        if widget.key.startswith("hp-hurdle-"):
            widget.set_value(dict(years=2, rate=10., low=16., high=40.)[widget.key.rsplit("-", 1)[-1]])
    assert compare() == rows
    assert any("Draft exit P/E" in w.proto.body for w in app.get("html"))
    append_journal_entry(journal, replace(thesis, entry_id="decision", entry_type="review",
                                          recorded_at="2026-09-01T11:00:00Z", evidence_direction="supported",
                                          source="Release", source_ref="Annual", summary="Cost pressure eased."))
    assert not compare() and any("Higher renewal costs." in t.value for t in app.text)
    append_journal_entry(journal, _note(thesis, "equal", "2026-10-30T20:00:00Z", "At the close."))
    assert not compare() and any("before the close" in c.value for c in app.caption)
    append_journal_entry(journal, _note(thesis, "other", "2026-10-29T10:00:00Z", "Earlier conflict."))
    assert compare() == rows and any("2026-10-29" in c.value and "2026-10-30" in c.value for c in app.caption)


def test_valuation_timeline_rejects_ties_and_backdated_revisions_and_never_borrows_later_notes():
    from src.holdings_valuation_memory import thesis_window

    thesis = _thesis("FICT")
    saved = datetime(2025, 10, 31, 2, tzinfo=timezone.utc)
    revision = replace(thesis, entry_id="later", supersedes_entry_id=thesis.entry_id,
                       recorded_at="2025-11-12T00:00:00Z")
    assert thesis_window((revision,), saved, PEER_NOW) is None
    assert thesis_window((thesis, revision), saved, saved).replacement is None
    for stamp in (thesis.recorded_at, saved.isoformat(), "2025-08-01T11:59:00Z"):
        with pytest.raises(ValueError):
            thesis_window((thesis, replace(revision, recorded_at=stamp)), saved, PEER_NOW)
    tied = _note(thesis, "equal", saved.isoformat(), "Same instant.")
    wrong = replace(tied, entry_id="other", thesis_id="another", recorded_at="2025-11-08T00:00:00Z")
    window = thesis_window((thesis, tied, wrong, revision), saved, PEER_NOW)
    assert not window.before and not window.after and window.replacement == revision
