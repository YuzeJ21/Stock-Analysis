"""Common margin assumptions can move two saved models, even when prices are missing."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest

from src import holdings_revision_exposure as exposure
from src.company_sec_online_preview import _utc_timestamp
from src.online_research_tools import run_online_scenario
from test_holdings_filing_revisions import (
    KEY, _capture_dcf, _open, _revised, _stamp, _table, _widget, revisions, window,
)


def test_both_orders_reconcile_and_missing_mixed_scenarios_stay_unverified(monkeypatch):
    (profile, context, history, _, _), item = _revised(monkeypatch)
    pair = revisions.compare(KEY, item, history[KEY], context, {}, profile.revision)
    first = pair.before.inputs
    later = pair.after.inputs | {"wacc": .095}
    updated = run_online_scenario(pair.snapshot["context"], later)
    case = replace(pair, after=replace(pair.after, inputs=later, model=updated))
    effects = exposure.replay(case)
    margin, rate = effects["fcf_margin"], effects["wacc"]
    assert first["fcf_margin"] > later["fcf_margin"]
    assert margin.direction == exposure.DOWN and rate.direction == exposure.UP
    assert margin.first + rate.last == rate.first + margin.last == case.closing-case.prior.enterprise
    assert margin.first != margin.last and margin.removing == "Reverses move"
    assert effects["forecast_years"].direction == exposure.FLAT
    assert exposure.Effect(Fraction(10), Fraction(12), Fraction(9), Fraction(11)).direction == exposure.MIXED
    monkeypatch.setattr(exposure, "run_online_scenario", lambda *a: {"status": "invalid"})
    missing = exposure.replay(case)
    assert "fcf_margin" not in missing and "wacc" not in missing
    assert missing["forecast_years"].direction == exposure.FLAT


def test_late_links_unverified_and_preceding_quarter_must_be_in_both_saves(monkeypatch):
    (profile, context, history, _, _), item = _revised(monkeypatch)
    pair = revisions.compare(KEY, item, history[KEY], context, {}, profile.revision)
    effects = {KEY: exposure.replay(pair)}
    unknown = profile.positions[1].identity
    groups = exposure.partition({KEY: _utc_timestamp(item.entry.saved_at), unknown: None}, "fcf_margin",
                                effects, {KEY: item}, {KEY: pair})
    assert groups[exposure.UNKNOWN] == [KEY, unknown]
    earlier = replace(item.operating, earlier_reports=(item.result.report,))
    with pytest.raises(revisions.Unverified, match="every quarter"):
        revisions.compare(KEY, replace(item, operating=earlier), history[KEY], context, {}, profile.revision)


def test_two_independent_changes_share_margin_exposure_across_the_full_portfolio(tmp_path, monkeypatch):
    data, _ = _revised(monkeypatch)
    profile, _, history, _, capture = data
    second = profile.positions[1].identity
    capture(second, 104)
    history[second].insert(0, _stamp(_capture_dcf(history[second][0]["context"], .18), "2026-05-04T17:40:00Z"))
    values = {p.ticker: Decimal(v) for p, v in zip(profile.positions, (35, 25, 30, 10), strict=True)}
    monkeypatch.setattr(window, "_prices", lambda *a: (values, "2026-05-01"))
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, revisions.OPEN).check().run()
    assert len(_table(app, revisions.TITLE)) == 2
    _widget(app.checkbox, exposure.OPEN).check().run()
    assert _table(app, exposure.TITLE)[0] == [
        "FCFF margin", "—", "FICT, MOCK · 60.00%", "—", "—", "SAMP, TEST · 40.00%"]
    rows = _table(app, exposure.DETAIL)
    assert [r[1] for r in rows] == ["25% → 22%", "20% → 18%"]
    assert all(r[2] == r[3] == r[4] and r[-1] == "Erases move" for r in rows)
    assert any("FICT, MOCK · 60.00%" in t.value for t in app.text)
    monkeypatch.setattr(window, "_prices", lambda *a: ({}, None))
    app.run()
    _widget(app.checkbox, revisions.OPEN).check().run()
    _widget(app.checkbox, exposure.OPEN).check().run()
    assert _table(app, exposure.TITLE)[0][2] == "FICT, MOCK"
