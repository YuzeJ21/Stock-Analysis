"""Changing the source of a business risk can increase downside even with less sales exposed."""
from dataclasses import replace
from decimal import Decimal

import pytest

from src.holdings_candidate_event_risk import Hypothesis, Inputs, compare
from src.holdings_event_demand import Demand
from src.holdings_watchlist_fit import WatchlistResearch
from test_holdings_business_review import _table, _widget
from test_holdings_growth_review import _business_plan, _shared_event_app, basket as basket, plans as plans


def _model(target, flow):
    terms = ((10, Decimal(2), 0), (20, Decimal(target), 0))
    return Hypothesis(Inputs((100., 10., 10.)), terms), Demand(-50., 100., flow)


def test_opposite_simultaneous_crossings_count_the_source_once_and_keep_unknowns_fixed():
    values = dict(A=Decimal(40), B=Decimal(20), C=Decimal(30), D=Decimal(10))
    models = {"A": _model("0.755", 10.), "B": _model("1.25495", -10.)}
    rows = compare(values, {"A", "B", "C"}, models, "A", "X", _model("1.25495", -10.), Decimal(100))
    assert [(r.start, r.end, r.below) for r in rows] == [(0, 4999, {"B", "X"}), (5000, 10000, {"A"})]
    assert [(r.before, r.after, r.effect) for r in rows] == [
        ((20, 50), (60, 90), "Higher"), ((40, 70), (0, 30), "Lower")]
    assert values["A"] == 40 and "X" not in values
    with pytest.raises(ValueError, match="same demand"):
        compare(values, {"A", "B"}, models, "A", "X", (models["B"][0], Demand(0., 50., 10.)), Decimal(10))
    with pytest.raises(ValueError, match="source"):
        compare(values, {"A", "B"}, models, "A", "D", models["B"], Decimal(10))


def test_saved_event_compares_only_selected_watchlist_business_and_withholds_stale_evidence(tmp_path, plans, monkeypatch):
    data, records = plans
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    records[:] = [_business_plan(a, 18.), _business_plan(b, 5.), c]
    original = tuple(records)
    loads = []
    def read(k):
        loads.append(k)
        return WatchlistResearch(None, "", tuple(data["history"][k]), data["inventories"][k])
    watchlist = {key: (issuer, None, lambda k=key: read(k))
                 for key, issuer in zip(data["history"], data["issuers"], strict=True)}
    candidate = data["profile"].positions[-1].identity
    data["profile"] = replace(data["profile"], positions=data["profile"].positions[:3])
    data["issuers"] = data["issuers"][:3]
    data["context"] = dict(checks=data["checks"], incomplete=set(), now=data["now"])
    data["review_sources"] = lambda **kwargs: ({}, watchlist)
    app = _shared_event_app(tmp_path, data, monkeypatch)
    _widget(app.checkbox, "Model one demand change through exposed sales").check().run()
    _widget(app.number_input, "Demand change from plan (%)").set_value(-50.)
    _widget(app.number_input, "AAA sales exposed (%)").set_value(100.)
    _widget(app.number_input, "AAA earnings per changed sales dollar (cents)").set_value(20.).run()
    assert not app.exception
    _widget(app.checkbox, "Would a watchlist company reduce exposure to this demand change?").check().run()
    assert not loads
    _widget(app.selectbox, "Watchlist business for this demand scenario").select("DDD").run()
    assert loads == [candidate] and not app.exception
    title = "Weight below both EPS targets under the same demand change"
    for field, value in (("exit sales (USD millions)", 100.), ("exit earnings margin (%)", 10.),
                         ("exit diluted shares (millions)", 10.), ("sales exposed (%)", 50.)):
        _widget(app.number_input, "DDD "+field).set_value(value)
    _widget(app.number_input, "Portion of AAA replaced in this test (%)").set_value(50.).run()
    assert not _table(app, title)
    _widget(app.number_input, "DDD earnings per changed sales dollar (cents)").set_value(80.).run()
    assert _table(app, title)[1] == [
        "8.59% to 80.49%", "—", "Yes", "0.00% to 70.00%", "15.00% to 85.00%", "Higher"]
    assert [r[-1] for r in _table(app, "When each business misses its earnings targets")] == [
        "Throughout", "From 80.50%", "Throughout", "From 8.59%"]
    _widget(app.number_input, "DDD sales exposed (%)").set_value(0.).run()
    assert _table(app, title)[-1][-2:] == ["15.00% to 85.00%", "Lower"]
    data["checks"][candidate]["price_status"] = "stale"
    app.run()
    assert not _table(app, title)
    assert tuple(records) == original and set(loads) == {candidate}
