"""Fictional guidance revisions, independently dated from explanations and filing outcomes."""
from dataclasses import replace
from datetime import datetime

from src import holdings_guidance as guidance, holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_prediction_guidance import _shift, timeline
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_fundamentals import KEY
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def _versions():
    original = guidance.Guidance(*KEY, ENTRY.start, ENTRY.end, "Revenues", "2025-07-06", "100", "108", False,
                                 "Initial range.", "https://example.org/initial", "2025-07-07T12:00:00Z")
    shifted = replace(original, published="2025-07-12", saved_at="2025-07-24T15:00:00Z", low="125", high="133",
                      wording="Higher range.", source="https://example.org/revision")
    withdrawn = replace(shifted, published="2025-08-01", low="", high="", withdrawn=True, wording="Withdrawn.",
                        saved_at="2025-08-05T16:00:00Z", source="https://example.org/withdrawn")
    reissued = replace(shifted, published="2025-08-19", saved_at="2025-08-20T16:00:00Z", low="109", high="125",
                       wording="Reissued range.", source="https://example.org/reissued")
    late = replace(original, published="2025-09-01", saved_at="2025-09-30T16:00:00Z")
    return original, shifted, withdrawn, reissued, late


def test_only_the_exact_guidance_recorded_in_time_can_change_the_pre_result_comparison():
    pair = Predictions("Revenues", "100", "110", "125", "140")
    link = journal.Link(*KEY, "Participant", "Revenue rises YoY.", ENTRY.start, ENTRY.end)
    original, shifted, withdrawn, reissued, late = _versions()
    assert _shift(pair, original, shifted) == "Midpoint alone"
    assert _shift(pair, original, replace(original, low="83", high="125")) == "Width alone"
    assert _shift(pair, original, replace(original, low="110", high="125")) == "Both changes needed"
    saved = datetime.fromisoformat(shifted.saved_at)
    data = (original, shifted, withdrawn, reissued, late, replace(late, basis="SalesRevenueNet"))
    first, last, changes = timeline(link, pair, data, saved, _NOW)
    assert first == "Original only" and last == "Both" and len(changes) == 5
    assert "same time" in changes[1][1] and "Published earlier" in changes[1][1]
    assert changes[2][-1] == "Withdrawn" and changes[3][-1] == "Reissued"
    assert changes[4][-2] == "Excluded"
    assert timeline(link, pair, data, saved, datetime.fromisoformat(withdrawn.saved_at))[1] == "Withdrawn"


def test_review_connects_revisions_to_original_predictions_and_withholds_disputed_results(
        tmp_path, portfolio, monkeypatch):
    sheet, _, key, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    pair = Predictions("Revenues", "100", "110", "125", "140")
    link = journal.Link(*key, "Company", "Revenue falls YoY.", ENTRY.start, ENTRY.end)
    plan = journal.RangeInvestigation("Demand paused.", "Mix improved.", (link,), "2025-11-05", "c"*64,
                                      "2025-07-20T16:00:00Z", ("Previous filing.",), (pair,))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, sheet.revision, None, lambda fd, now: (plan, plan))
    clock = _NOW
    monkeypatch.setattr(guidance, "_now", lambda: clock)
    for row in _versions():
        clock = datetime.fromisoformat(row.saved_at)
        guidance._save(tmp_path, sheet.revision, guidance.saved_guidance(tmp_path)[1], row)
    clock = _NOW
    original = guidance.saved_guidance(tmp_path)
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-05 ET").click().run()
    _widget(app.checkbox, "Did guidance change which predictions overlapped?").check().run()
    summary = "Guidance overlap and the filed result"
    detail = "Guidance changes against precommitted ranges"
    assert _table(app, summary)[0][2:] == ["Original only", "Both", "USD 130", "Alternative only"]
    rows = _table(app, detail)
    assert [r[-1] for r in rows] == ["$22.00 above", "Within range", "—", "$5.00 above", "—"]
    assert rows[-1][-3] == "Excluded" and any("Reissued range" in w.value for w in app.text)
    assert _widget(app.radio, "My judgment").value is None
    portfolio[1][key]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, summary)[0][-1].startswith("Unknown")
    assert all(r[-1] == "—" for r in _table(app, detail))
    assert guidance.saved_guidance(tmp_path) == original and not journal.load_tests(tmp_path, sheet, _NOW)[1]


def test_daily_reads_a_single_company_change_rejects_a_stale_click_and_reopens_after_reissue(
        tmp_path, portfolio, monkeypatch):
    from src.holdings_prediction_guidance import changes
    from test_holdings_daily import _daily
    from test_holdings_daily_session import _questions, _select
    from test_holdings_review_ui import _section

    sheet, _, key, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    pair = Predictions("Revenues", "100", "110", "125", "140")
    link = journal.Link(*key, "Company", "Revenue falls YoY.", "2026-10-01", "2026-12-31")
    plan = journal.RangeInvestigation("Private explanation.", "Private alternative.", (link,), "2027-02-05",
                                      "c"*64, "2026-11-01T16:00:00Z", ("Earlier filing.",), (pair,))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, sheet.revision, None, lambda fd, now: (plan, plan))
    initial, revised, withdrawal, issued, _ = _versions()

    def add(row, day):
        clock = datetime.fromisoformat(day+"T19:00:00Z")
        with monkeypatch.context() as patch:
            patch.setattr(guidance, "_now", lambda: clock)
            entry = replace(row, start=link.start, end=link.end, published=day, saved_at=clock.isoformat())
            guidance._save(tmp_path, sheet.revision, guidance.saved_guidance(tmp_path)[1], entry)

    add(initial, "2026-10-20")
    app = _open(tmp_path)
    assert "Guidance overlap changed" not in _daily(app)
    add(revised, "2026-11-15")
    app.run()
    assert "Guidance overlap changed" in _daily(app) and "Private explanation" not in _daily(app)
    assert not any("Higher range" in t.value for t in app.text)
    add(withdrawal, "2026-11-29")
    next(b for b in app.button if b.label.startswith("Inspect guidance change")).click().run()
    assert not app.exception and any("guidance comparison changed" in w.value for w in app.warning)
    title = "Guidance overlap and the filed result"
    assert not _table(app, title)
    _section(app, "Overview")
    app.button(key="hp-reading-start").click().run()
    phrase = "Does guidance still fit"
    _select(app, phrase)
    assert any("Original only → Withdrawn" in w.value for w in app.text)
    _widget(app.button, "Read and continue").click().run()
    assert any(q.startswith("Read ·") and phrase in q for q in _questions(app).options)
    add(issued, "2026-12-12")
    app.run()
    assert any(q.startswith("Changed ·") and phrase in q for q in _questions(app).options)
    _select(app, phrase)
    _widget(app.button, "Inspect guidance and predictions").click().run()
    assert _table(app, title)[0][2:5] == ["Original only", "Both", "—"]
    assert _widget(app.selectbox, "Portfolio test").value == journal.reference(plan)
    plans, latest, _ = journal.load_tests(tmp_path, sheet, _NOW)
    assert not latest and not changes(plans, guidance.saved_guidance(tmp_path)[0], _NOW.replace(day=31))
