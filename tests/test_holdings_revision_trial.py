"""Forward-only revision tests with fictional private forecasts and synthetic filings."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json

from src import holdings_expectations as final, holdings_first_estimates as first, holdings_passage_review as local
from src.holdings_revision_trial import Revision, Trial, earlier, pick
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import _held
from test_holdings_first_estimates import _open
from test_holdings_fundamentals import KEY, NOW, _context
from test_holdings_profile import _load

_PERIODS = (("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30"), ("2025-07-01", "2025-09-30"))


def _change(index, amount):
    start, end = _PERIODS[index]
    a = first.FirstEstimate(*KEY, start, end, "Revenues", "90", start+"T09:00:00Z", "")
    b = replace(a.as_forecast(), usd="110", saved_at=start[:5]+f"{3*index+2:02d}-14T09:00:00Z")
    stamp = datetime.fromisoformat(end+"T12:00:00Z") + timedelta(days=31)
    return Revision(a, b, final.ReportedQuarter(KEY, b, stamp, {"Revenues": Decimal(amount)}))


def test_held_out_result_scores_but_cannot_pick_the_fraction_or_break_a_tie():
    a, b, later = [_change(index, "100") for index in range(3)]
    prior = earlier(later.lock, (later, a, b, b))
    assert prior == (b, a)
    good = Trial(later, prior)
    bad = Trial(_change(2, "115"), prior)
    assert good.choice == bad.choice == "Half"
    assert good.score == "Closer" and bad.score == "Farther"
    assert Trial(_change(2, "105"), prior).score == "Tied"
    assert pick((a, _change(1, "90"))) == "No unique leader"
    assert pick((a, _change(1, "105"))) == "Fewer than two wins"
    assert Trial(later, (_change(0, "110"), _change(1, "111"))).score == "Same forecast"
    cutoff = datetime.fromisoformat(later.lock.saved_at)
    for wrong in (replace(b, report=replace(b.report, accepted_at=cutoff)),
                  replace(b, lock=replace(b.lock, basis="SalesRevenueNet")),
                  replace(b, lock=replace(b.lock, ticker="MOCK")),
                  replace(b, lock=replace(b.lock, saved_at="2025-03-28T00:00:00Z"))):
        assert pick(earlier(later.lock, (a, wrong))) == "Too little history"


def test_later_lock_trace_uses_only_earlier_filings_on_device_and_withholds_stale_cases(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    clock = datetime(2025, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(final, "_now", lambda: clock)
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: calls.append(json.loads(raw)) or "B persistence")
    for i, (start, end) in enumerate(_PERIODS):
        first_value, last_value = [(90, 110), (110, 130), (103, 161)][i]
        clock = datetime.fromisoformat(start+"T09:00:00Z")
        rev = final.expectations(tmp_path)[1]
        first._save(tmp_path, sheet.revision, first.first_estimates(tmp_path)[1], rev, KEY, start, end,
                    "Revenues", str(first_value), "Private initial note.")
        clock += timedelta(days=45)
        final._save(tmp_path, (KEY,), rev, KEY, start, end, "Revenues", str(last_value),
                    reason="Orders were higher." if i == 2 else "Private old note.", alternative="Timing changed.")
    clock = NOW
    saved = final.expectations(tmp_path), first.first_estimates(tmp_path)
    app = _open(tmp_path, sheet)
    ctx = _context()
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    _widget(app.checkbox, "Would earlier revision habits have helped later?").check().run()
    title = "Revision habits on later filings"
    assert _table(app, title)[0][2:] == ["2025-09-30", "2", "Half", "$132.00", "$130.00", "Closer"]
    assert any("Replay $2.00 · Final $31.00 · First $27.00" in w.value for w in app.text)
    _widget(app.checkbox, "Question my revision using earlier results only").check().run()
    assert not calls
    _widget(app.button, "Ask this Mac about my earlier revisions").click().run()
    assert not app.exception and len(calls) == 1 and len(calls[0]["passages"]) == 2
    assert calls[0]["assumption"] == "Orders were higher."
    assert all(s not in str(calls) for s in ("FICT", "Private", "2025-09-30", "$161.00", "https://"))
    assert any("Question about 2025-03-31" in w.value for w in app.text)
    app.session_state.coverage = {KEY: "Incomplete"}
    app.run()
    assert not app.exception and not _table(app, title)
    assert not any("Question about 2025-03-31" in w.value for w in app.text)
    assert len(calls) == 1 and saved == (final.expectations(tmp_path), first.first_estimates(tmp_path))
