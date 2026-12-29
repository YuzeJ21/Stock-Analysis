"""One annual sales target can have two growth inputs with very different cash flow paths."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

import pytest

from src import holdings_revision_preview as preview
from src.holdings_dcf_progress import verified_dcf
from test_holdings_filing_impact import KEY, PERIOD, _open, _ready, _table, _widget, window


def test_one_sales_target_with_two_growth_paths_and_no_false_exact_solution(monkeypatch):
    profile, context, history, entries, _ = _ready(monkeypatch)
    item = window.readings(profile, entries, PERIOD, context, history, {})[KEY]
    saves = history[KEY]
    case, _ = verified_dcf(KEY, saves, context, {}, profile.revision)
    save = next(s for s in saves if s["snapshot_sha256"] == case.snapshot_sha256)
    reported, desired = preview.target_sales(item, preview.OWN, "372.60")
    assert (reported, desired) == (117, Decimal("489.60"))
    a, b = preview.solve(case, save, desired, reported)
    assert (a.bp, b.bp) == (880, 1000)
    assert a.sales == b.sales == desired and a.ev > b.ev == item.operating.enterprise
    assert a.cash > b.cash
    nearby = preview.solve(case, save, Decimal("489.61"), reported)
    assert {p.sales for p in nearby} == {Decimal("489.60"), Decimal("489.64")}
    assert not preview.solve(case, save, Decimal("900"), Decimal("700"))
    with pytest.raises(ValueError):
        preview.solve(case, dict(save, snapshot_sha256="e"*64), desired, reported)
    for amount in ("1e2", "-2", "5.002", "NaN"):
        with pytest.raises(ValueError):
            preview.target_sales(item, preview.OWN, amount)
    with pytest.raises(ValueError):
        preview.target_sales(replace(item, entry=replace(item.entry, usd="780")), preview.LOCK, "")


def test_no_saved_revision_is_needed_to_compare_a_new_target_without_writing(tmp_path, monkeypatch):
    data = _ready(monkeypatch)
    original = deepcopy(data[2])
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, preview.OPEN).check().run()
    assert _table(app, preview.TITLE)
    assert any("Annual sales target $497.80" in t.value for t in app.text)
    _widget(app.radio, "Sales still to come").set_value(preview.LOCK).run()
    assert any("Annual sales target $492.60" in t.value for t in app.text)
    _widget(app.radio, "Sales still to come").set_value(preview.OWN).run()
    _widget(app.text_input, "Remaining sales after this quarter in full USD").input("372.60").run()
    assert [r[:3] for r in _table(app, preview.TITLE)] == [
        ["8.80%", "$489.60", "$0.00"], ["10.00%", "$489.60", "$0.00"]]
    assert any("different later cash flows" in c.value for c in app.caption)
    assert data[2] == original and not list(tmp_path.iterdir())
