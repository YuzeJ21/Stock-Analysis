"""Use only sales already filed to challenge the later growth and cash margin of an annual path."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest

from src import holdings_revision_requirements as tests
from test_holdings_revision_preview import KEY, PERIOD, _open, _ready, _table, _widget, preview, verified_dcf, window


def test_hold_first_cash_fixed_and_restore_each_path_at_a_single_later_margin(monkeypatch):
    profile, context, history, entries, _ = _ready(monkeypatch)
    saves = history[KEY]
    item = window.readings(profile, entries, PERIOD, context, history, {})[KEY]
    model, _ = verified_dcf(KEY, saves, context, {}, profile.revision)
    original = next(s for s in saves if s["snapshot_sha256"] == model.snapshot_sha256)
    desired = Decimal("489.60")
    a, b = preview.solve(model, original, desired, Decimal("117"))
    pace = tests.comparison(item, desired)
    assert pace.rate == pace.latest == Fraction(".17")
    assert pace.needed == Fraction("372.60")/350-1
    assert not tests.comparison(item, Decimal(115))
    assert not tests.comparison(replace(item, operating=replace(item.operating, annual_sales=100)), desired)
    same = tests.hurdle(model, a, Fraction(".088"))
    assert float(same.value) == pytest.approx(float(a.ev)) and float(same.margin) == pytest.approx(.2)
    left, right = (tests.hurdle(model, p, pace.rate) for p in (a, b))
    assert float(left.value) == pytest.approx(float(right.value))
    assert 0 < right.margin < left.margin < Fraction(".2")
    assert not tests.hurdle(model, a, Fraction(".401"))
    assert not tests.hurdle(model, replace(a, rates=(.088,)), Fraction(".1"))
    assert not tests.hurdle(model, a, Fraction("-.5")).supported


def test_observed_growth_challenge_is_optional_and_traces_original_quarters(tmp_path, monkeypatch):
    app = _open(tmp_path, monkeypatch, _ready(monkeypatch))
    _widget(app.checkbox, preview.OPEN).check().run()
    _widget(app.radio, "Sales still to come").set_value(preview.OWN).run()
    _widget(app.text_input, "Remaining sales after this quarter in full USD").input("372.60").run()
    assert not _table(app, tests.TITLE)
    _widget(app.checkbox, tests.OPEN).check().run()
    assert _table(app, tests.TITLE) == [
        [tests.YTD, "+17.00%", "$409.50", "−$36.90", "−10.54 pp"]]
    rows = _table(app, tests.CASH)
    assert len(rows) == 2 and rows[0][3] == rows[1][3] and rows[0][-1] != rows[1][-1]
    assert {link.label for link in app.get("link_button") if link.label.startswith("Direct 10-Q")} == {
        "Direct 10-Q · 2025-03-31", "Direct 10-Q · 2026-03-31"}
