"""A range of possible sales can conceal otherwise distinct operating margin expectations."""
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction

from src import holdings_margin_distinction as gap
from test_holdings_prediction_alignment import (
    ENTRY, Predictions, _NOW, _open, _plan, _section, _shared_filing_setup, _table, _widget,
    forecasts, journal, portfolio as portfolio,
)

BANDS = Predictions("Revenues", "7", "8", "10", "11")


def test_separate_margin_ranges_can_share_profit_only_at_the_quiet_endpoint():
    entry = replace(ENTRY, basis="Revenues", usd="120", low_usd="100", high_usd="130",
                    review_when="Above", review_usd="125")
    assert gap.ranges(entry, BANDS)[-1] == (10, Fraction("10.40"))
    assert gap.ranges(entry, BANDS, quiet=True)[-1] == (10, 10)
    narrower = replace(entry, review_usd="124.99")
    assert gap._label(gap.ranges(narrower, BANDS, quiet=True)[-1]) == gap.NONE
    assert gap.ranges(replace(entry, review_usd="99"), BANDS, quiet=True) is None
    losses = Predictions("Revenues", "-8", "-7", "-11", "-10")
    assert gap.ranges(entry, losses, quiet=True)[-1] == (-10, -10)
    threshold = replace(entry, review_when="Below", review_usd="104.01")
    assert gap._label(gap.ranges(threshold, losses, quiet=True)[-1]) == gap.NONE


def test_preview_carries_the_other_holding_and_rejects_changed_margin_assumptions(tmp_path, portfolio, monkeypatch):
    profile, _, key, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    peer = profile.positions[1].identity
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    period = "2027-01-01", "2027-03-31"
    links = tuple(journal.Link(*k, "Orders", "Operating margin falls YoY.", *period) for k in (key, peer))
    plan = replace(_plan(key, *period, _NOW-timedelta(days=2)), links=links,
                   opening=("First quarter", "Second company"), predictions=(BANDS, BANDS))
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    forecasts._save(tmp_path, tuple(p.identity for p in profile.positions), None, peer, *period,
                    "Revenues", "110")
    app = _open(tmp_path)
    _section(app, "Financials")

    def run(action=None):
        if action:
            _widget(app.button, action).click()
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    _widget(app.text_input, "My expectation in full USD").input("120")
    _widget(app.text_input, "Lowest expected USD").input("100")
    _widget(app.text_input, "Highest expected USD").input("130")
    _widget(app.selectbox, "Revisit if reported amount is").select("Above")
    _widget(app.text_input, "Review threshold in full USD").input("125")
    run("Preview before locking")
    assert _table(app, gap.TITLE) == [
        ["FICT", "$100.00 to $130.00", "$7.00 to $10.40", "$10.00 to $14.30", "$10.00 to $10.40", "$10.00"],
        ["MOCK", "$110.00", "$7.70 to $8.80", "$11.00 to $12.10", "Separate", "Separate"]]
    assert any("FICT · The margin ranges are separate" in t.value for t in app.text)
    assert not _table(app, "Distance to my explanation ranges")
    another = replace(plan, event="A new explanation.", saved_at=(_NOW-timedelta(hours=1)).isoformat())
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (another, another))
    run("Save my expectation")
    assert len(forecasts.expectations(tmp_path)[0]) == 1 and any("Preview" in w.value for w in app.warning)
    run("Preview before locking")
    assert any("A new explanation." in t.value for t in app.text)
    run("Save my expectation")
    assert [r.usd for r in forecasts.expectations(tmp_path)[0]] == ["110", "120"]
