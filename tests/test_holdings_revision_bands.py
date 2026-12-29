"""The separately saved point can be closer even with an in-range, unflagged result."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from src import holdings_expectations as final, holdings_first_estimates as first
from src.holdings_revision_bands import bands, verdict
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY, _held
from test_holdings_first_estimates import _open
from test_holdings_fundamentals import KEY, NOW, _context
from test_holdings_profile import _load


def test_exact_fractional_ties_survive_a_decrease_across_zero():
    a = first.FirstEstimate(*KEY, ENTRY.start, ENTRY.end, ENTRY.basis, "0.01", BEFORE.isoformat(), "")
    b = replace(ENTRY, usd="-0.02", low_usd="-1", high_usd="2", review_when="Above", review_usd="0",
                saved_at=(BEFORE+timedelta(minutes=1)).isoformat())
    rows = bands(a, b)
    for raw, change, closest, rule in [
        ("-0.0125", "Closer", "Half / Revised", "Quiet"),
        ("-0.005", "Tied", "Half", "Quiet"),
        ("0", "Farther", "Half", "Quiet"),
        ("0.0025", "Farther", "First / Half", "Flagged")]:
        point = Decimal(raw)
        part, = [p for p in rows if p.touches(point, point)]
        assert part.fit == verdict(a, b, point) == (change, closest, rule)
    assert bands(a, replace(b, usd="0.01")) == ()
    assert not bands(a, replace(b, basis="ProfitLoss"))


def test_preview_then_lock_and_verify_a_quiet_revision_against_the_original_filing(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    clock = BEFORE
    monkeypatch.setattr(final, "_now", lambda: clock)
    app = _open(tmp_path, sheet)
    _widget(app.checkbox, "Record a first estimate before reviewing feedback").check().run()
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end)).run()
    app.text_input[0].set_value("12")
    _widget(app.button, "Save first estimate privately").click().run()
    original = first.first_estimates(tmp_path)
    clock += timedelta(hours=2)
    for label, value in (("My expectation in full USD", "20"), ("Lowest expected USD", "10"),
                         ("Highest expected USD", "22"), ("Review threshold in full USD", "13")):
        _widget(app.text_input, label).input(value)
    _widget(app.selectbox, "Revisit if reported amount is").select("Below")
    _widget(app.button, "Preview before locking").click().run()
    title = "Revision outcomes within my range"
    assert _table(app, title)[1] == ["[13 to 14)", "Farther", "First", "Quiet"]
    assert any("extra error with a quiet rule · $6.00 at a result of $13.00" in t.value for t in app.text)
    with monkeypatch.context() as change:
        change.setattr("src.holdings_revision_bands._read", lambda *a: ((), None))
        _widget(app.button, "Save my expectation").click().run()
        assert not final.expectations(tmp_path)[0] and any("Preview" in w.value for w in app.warning)
    _widget(app.button, "Preview before locking").click().run()
    _widget(app.button, "Save my expectation").click().run()
    assert len(final.expectations(tmp_path)[0]) == 1
    clock = NOW
    ctx = _context()
    app = _open(tmp_path, sheet)
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    _widget(app.checkbox, "Did an in-range revision add error without review?").check().run()
    assert _table(app, "Revisions checked against the filed result")[0][-5:] == [
        "Inside", "Farther", "First", "Quiet", "Yes"]
    assert _table(app, title)[1][-1] == "Yes"
    assert first.first_estimates(tmp_path) == original
