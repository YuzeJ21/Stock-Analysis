"""Only filings strictly between independent saves support this comparison."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from src import holdings_expectations as final, holdings_first_estimates as initial
from src.holdings_revision_timing import reactions
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY, _held
from test_holdings_first_estimates import _open
from test_holdings_fundamentals import KEY, NOW, _context
from test_holdings_profile import _load


def test_conflicts_wrong_period_or_tied_times_cannot_explain_a_revision():
    before = replace(ENTRY, start="2025-04-01", end="2025-06-30", usd="-5", saved_at="2025-05-31T00:00:00Z")
    first = initial.FirstEstimate(*KEY, ENTRY.start, ENTRY.end, ENTRY.basis, "-10", "2025-07-01T00:00:00Z", "")
    lock = replace(ENTRY, saved_at="2025-08-05T00:00:00Z", usd="-12.01")
    quarter = final.ReportedQuarter(KEY, SimpleNamespace(start=before.start, end=before.end),
                                    datetime(2025, 8, 1, tzinfo=timezone.utc), {ENTRY.basis: Decimal(0)})

    def compare(earlier=before, report=quarter, start=first, end=lock):
        cases = [(start, end, None, "", None, None)]
        return list(reactions(cases, [(earlier, "", "", report)], lambda _: True, NOW))

    row, = compare()
    assert (row.direction, row.boundary, row.score) == ("Against surprise", Decimal("-11.005"), "Unscored")
    assert not compare(start=replace(first, saved_at=quarter.accepted_at.isoformat()))
    assert not compare(end=replace(lock, saved_at=quarter.accepted_at.isoformat()))
    assert not compare(report=replace(quarter, conflicts={ENTRY.basis}))
    assert not compare(earlier=replace(before, basis="ProfitLoss"))
    assert not compare(earlier=replace(before, end="2025-06-29"))
    assert not compare(start=replace(first, saved_at=before.saved_at))


def test_financials_replays_separately_saved_amounts_and_removes_stale_filing_timing(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    clock = datetime(2025, 5, 24, tzinfo=timezone.utc)
    monkeypatch.setattr(final, "_now", lambda: clock)
    final._save(tmp_path, (KEY,), None, KEY, "2025-04-01", "2025-06-30", "Revenues", "110")
    revision = final.expectations(tmp_path)[1]
    clock = datetime(2025, 7, 8, tzinfo=timezone.utc)
    initial._save(tmp_path, sheet.revision, None, revision, KEY, ENTRY.start, ENTRY.end, "Revenues", "100",
                  "Renewals remained steady.")
    clock = datetime(2025, 8, 9, tzinfo=timezone.utc)
    final._save(tmp_path, (KEY,), revision, KEY, ENTRY.start, ENTRY.end, "Revenues", "140",
                reason="A new product launched.")
    clock = NOW
    history = final.expectations(tmp_path), initial.first_estimates(tmp_path)
    app = _open(tmp_path, sheet)
    ctx = _context()
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    label = "Did following the prior quarter’s surprise help?"
    _widget(app.checkbox, label).check().run()
    title = "Filing and revision history"
    assert _table(app, title)[0][2:] == ["2025-06-30", "+$10.00", "2025-09-30", "+$40.00",
                                         "With surprise", "Closer"]
    assert _table(app, "Revisions after a prior quarter surprise")[0][2:] == ["1", "1", "0", "0", "0"]
    assert any("above $120.00" in c.value for c in app.caption)
    assert any("Closer · Overshot" in x.value for x in app.text)
    app.session_state.coverage = {KEY: "Incomplete"}
    app.run()
    assert not _table(app, title) and history == (final.expectations(tmp_path), initial.first_estimates(tmp_path))
