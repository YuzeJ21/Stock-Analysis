"""The share basis belongs to the pre-lock company, independent of the position."""
from dataclasses import replace
from fractions import Fraction

import pytest

from src import holdings_filing_equity as equity
from test_holdings_filing_impact import KEY, PERIOD, _open, _ready, _table, _widget, impact, window


def _inputs(data):
    profile, context, history, entries, _ = data
    item = window.readings(profile, entries, PERIOD, context, history, {})[KEY]
    model = item.operating
    record = equity.capital.Entry(*KEY, model.filing["period_end"], model.snapshot_id, model.snapshot_sha256,
                                  model.saved, "100", "150", "10", "Synthetic common basis", "2026-03-15T12:00:00Z")
    return item, impact.market(profile.positions[0], item.result, profile, context), record, context["checks"][KEY]


def test_exact_per_share_bridge_and_inverted_or_flat_ranges(monkeypatch):
    item, move, record, check = _inputs(_ready(monkeypatch))
    row, issue = equity.resolve(KEY, item, move, [record], check)
    assert not issue and row.opening == (item.operating.enterprise - 50) / 10
    assert row.price_change == -10 and row.crossing == "Below both"
    assert row.change(0) == item.operating.temporary / 10
    assert row.change(1) == item.operating.lasting / 10
    assert replace(row, price_change=row.change(Fraction(1, 2))).crossing == "50.00%"
    inverted = replace(row, temporary=-1, lasting=-5, price_change=-2)
    assert inverted.crossing == "25.00%"
    assert replace(inverted, price_change=-1).crossing == "0%"
    assert replace(inverted, price_change=-5).crossing == "100%"
    assert replace(inverted, price_change=0).crossing == "Above both"
    assert replace(inverted, temporary=-2, lasting=-2).crossing == "Any share"
    with pytest.raises(ValueError):
        row.change(-1)


def test_no_capital_lookahead_or_substitution_or_exhausted_equity(monkeypatch):
    item, move, record, check = _inputs(_ready(monkeypatch))
    later = replace(record, saved_at=item.entry.saved_at, shares="20")
    assert equity.resolve(KEY, item, move, [later, record], check)[0].record == record
    for records in ([], [later], [replace(record, snapshot_sha256="f"*64)], [replace(record, ticker="TEST")],
                    [record, replace(record, shares="11")], [replace(record, claims="2000")]):
        assert equity.resolve(KEY, item, move, records, check)[0] is None
    for evidence in ({}, {"last_split": "2026-03-16"}, {"last_split": "invalid"}):
        assert equity.resolve(KEY, item, move, [record], evidence)[0] is None
    assert equity.resolve(KEY, item, replace(move, reason="Missing close"), [record], check)[0] is None


def test_review_required_again_after_a_capital_change(tmp_path, monkeypatch):
    data = _ready(monkeypatch)
    records = [_inputs(data)[2]]
    monkeypatch.setattr(equity.capital, "history", lambda root: (tuple(records), "test"))
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, "Compare modeled value per share with the price move").check().run()
    assert not _table(app, equity.TITLE) and any("Common shares 10" in t.value for t in app.text)
    _widget(app.checkbox, equity.REVIEW).check().run()
    assert _table(app, equity.TITLE)[0][:8] == [
        "FICT", "$133.80", "+$0.15", "+$2.32", "−$10.00", "Below both", "+$1.24", "+$11.24"]
    _widget(app.slider, "Share of the sales difference carried beyond year one (%)").set_value(100).run()
    assert _table(app, equity.TITLE)[0][7] == "+$12.32"
    records[0] = replace(records[0], shares="20")
    app.run()
    assert not app.exception and not _table(app, equity.TITLE)
    assert not _widget(app.checkbox, equity.REVIEW).value
    assert _table(app, impact.TITLE)
