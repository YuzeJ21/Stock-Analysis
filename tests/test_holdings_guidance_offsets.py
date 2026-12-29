"""Fictional prospective first estimates, dated guidance, final locks and a checked direct 10-Q."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from src import holdings_expectations as final, holdings_first_estimates as first, holdings_guidance as guides
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY, _held
from test_holdings_first_estimates import _open, _text
from test_holdings_fundamentals import KEY, NOW, _context
from test_holdings_profile import _load, _path


def _guide(days, low="90", high="110"):
    stamp = BEFORE + timedelta(days=days)
    return guides.Guidance(*KEY, ENTRY.start, ENTRY.end, "Revenues", str(stamp.date()), low, high,
                           not low, "Quarterly outlook.", f"https://example.org/day{days}", stamp.isoformat())


def _pair():
    opening = first.FirstEstimate(*KEY, ENTRY.start, ENTRY.end, "Revenues", "105",
                                  (BEFORE + timedelta(days=3)).isoformat(), "Customer growth.")
    locked = replace(ENTRY, basis="Revenues", usd="145", saved_at=(BEFORE + timedelta(days=20)).isoformat())
    return opening, locked


def test_midpoint_adjustment_keeps_subcent_precision_and_ignores_future_rows():
    from src.holdings_guidance_offsets import compare

    opening, locked = _pair()
    start, update = _guide(1), _guide(8, "95", "105.01")
    current, issue = compare(opening, locked, (start, update, _guide(20, "", ""), _guide(22)))
    assert not issue
    assert current.midpoint_change == Decimal("0.005")
    assert current.carried == Decimal("105.005")
    assert current.extra == Decimal("39.995")
    unchanged, issue = compare(opening, locked, (start,))
    assert not issue and unchanged.carried == 105 and not unchanged.midpoint_change
    assert compare(opening, locked, (_guide(1, "0", "0"), _guide(8, "0", "0")))[0].carried == 105


def test_dont_bridge_withdrawals_late_guidance_or_changed_estimate_definitions():
    from src.holdings_guidance_offsets import compare

    opening, locked = _pair()
    start, update = _guide(1), _guide(8, "110", "130")
    for rows, reason in [
        ((_guide(3), update), "before the first"),
        ((start, _guide(7, "", ""), update), "withdrawn"),
        ((start, replace(update, published="2025-07-02")), "entered later"),
        ((start, _guide(8, "0", "0")), "negative"),
        ((replace(start, basis="SalesRevenueNet"), update), "before the first"),
    ]:
        case, issue = compare(replace(opening, usd="90"), locked, rows)
        assert case is None and reason in issue
    assert compare(opening, replace(locked, basis="SalesRevenueNet"), (start, update))[0] is None
    assert compare(opening, replace(locked, saved_at=opening.saved_at), (start,))[0] is None


def _prepare(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    now = BEFORE + timedelta(days=1)
    monkeypatch.setattr(final, "_now", lambda: now)
    monkeypatch.setattr(guides, "_now", lambda: now)
    guides._save(tmp_path, sheet.revision, None, _guide(1))
    now += timedelta(days=2)
    first._save(tmp_path, sheet.revision, None, None, KEY, ENTRY.start, ENTRY.end, "Revenues", "105", "Customer growth.")
    now += timedelta(days=5)
    guides._save(tmp_path, sheet.revision, guides.saved_guidance(tmp_path)[1], _guide(8, "110", "130"))
    now += timedelta(days=12)
    app = _open(tmp_path, sheet)
    _widget(app.selectbox, "US GAAP figure").select("Revenues").run()
    _widget(app.date_input, "Quarter starts").set_value(date.fromisoformat(ENTRY.start))
    _widget(app.date_input, "Quarter ends").set_value(date.fromisoformat(ENTRY.end)).run()
    _widget(app.text_input, "My expectation in full USD").set_value("145")
    _widget(app.button, "Preview before locking").click().run()
    return app, sheet


def test_preview_then_trace_an_improvement_that_lost_to_the_midpoint_change(tmp_path, monkeypatch):
    app, sheet = _prepare(tmp_path, monkeypatch)
    original = _path(tmp_path).read_bytes()
    text = _text(app)
    assert "Keeping my original gap · $125.00" in text
    assert "results above $135.00" in text and "Additional revision · +$20.00" in text
    assert not final.expectations(tmp_path)[0]
    _widget(app.button, "Save my expectation").click().run()
    assert not app.exception and final.expectations(tmp_path)[0][0].usd == "145"
    monkeypatch.setattr(final, "_now", lambda: NOW)
    monkeypatch.setattr(guides, "_now", lambda: NOW)
    ctx = _context()
    app = _open(tmp_path, sheet)
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    title = "Revenue revisions and the guidance midpoint"
    row, = _table(app, title)
    assert row[-4:] == ["$25.00", "$5.00", "$15.00", "−$10.00"]
    assert "closer than my first estimate but farther" in _text(app)
    sources = {b.proto.url for b in app.get("link_button")}
    assert {_guide(1).source, _guide(8).source} <= sources
    app.session_state.coverage = {KEY: "Incomplete"}
    app.run()
    assert not _table(app, title) and _path(tmp_path).read_bytes() == original


def test_preview_rechecks_first_estimate_and_earlier_transcription_at_lock(tmp_path, monkeypatch):
    app, _ = _prepare(tmp_path, monkeypatch)
    assert "Keeping my original gap" in _text(app)
    old_guides, old_first = guides._read, first._read

    def alter(reader, **changes):
        def read(*args):
            rows, revision = reader(*args)
            return (replace(rows[0], **changes), *rows[1:]), revision
        return read

    for module, reader in [(guides, alter(old_guides, low="88")), (first, alter(old_first, usd="102"))]:
        with monkeypatch.context() as local:
            local.setattr(module, "_read", reader)
            _widget(app.button, "Save my expectation").click().run()
            assert "Guidance changed or the preview" in _text(app)
            assert not final.expectations(tmp_path)[0]
