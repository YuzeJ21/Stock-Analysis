"""Duration tests use a synthetic inspected 10-K and the saved, normalized DCF path."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction

import pytest

from src.holdings_compensation_dcf import impact
from src.holdings_dcf_progress import verified_dcf
from src.holdings_drivers import _inspection_key
from src.holdings_reinvestment import compare
from src.valuation import discount_projected_fcfs
from test_holdings_business_review import _table, _widget
from test_holdings_compensation import _document
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_sales_progress import _capture_dcf
from test_holdings_watchlist_fit import _research, _shared_filing_setup


def _inputs(margin=.2):
    saved, inv = _research(KEY, _context(), _NOW.isoformat())
    return _capture_dcf(saved["context"], margin), inv


def test_ending_the_cost_before_terminal_restores_only_terminal_cash_at_the_saved_growth_rates():
    saved, inv = _inputs()
    state, version = _inspection_key(FICT, "annual", inv["packet_digest"], "v1")
    check = dict(filing_status="checked", filing_success_at=_NOW.isoformat())
    inspected = {state: (version, _document(inv))}
    context = dict(issuers={KEY: FICT}, incomplete=set(), inventories={KEY: inv}, checks={KEY: check},
                   coverage={KEY: "Checked"}, now=_NOW)
    model, issue = verified_dcf(KEY, [saved], context, inspected, "v1")
    annual, _ = compare(inspected, FICT, saved, inv, check, "Checked", "v1", _NOW)
    assert not issue
    row = impact(model, annual, 50)
    assert row.ongoing == Fraction(2, 3)
    assert row.first(row.temporary[2]) == 3 and row.first(row.ongoing) is None
    cash = model.model["projected_fcfs"]
    params = dict(wacc=model.inputs["wacc"], terminal_growth=model.inputs["terminal_growth"])
    _, _, terminal = discount_projected_fcfs(cash, **params)
    for n, drop in enumerate(row.temporary, 1):
        discounted, _, _ = discount_projected_fcfs([f/3 if i < n else f for i, f in enumerate(cash)], **params)
        assert float(row.original * (1-drop)) == pytest.approx(sum(discounted) + terminal)
    assert impact(model, annual, 0).ongoing == 0
    temporary = impact(model, annual, 75)
    assert temporary.ongoing is None
    assert float(temporary.original * (1-temporary.temporary[-1])) == pytest.approx(terminal)
    assert float(temporary.original * temporary.temporary[0]) == pytest.approx(cash[0]/1.1)
    with pytest.raises(ValueError, match="Match the annual"):
        impact(replace(model, annual=replace(model.annual, accession="changed")), annual, 50)


def test_owner_selects_unadjusted_models_and_new_valuation_clears_selection(tmp_path, portfolio, monkeypatch):
    profile, _, key, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    for check in portfolio[1].values():
        check.update(last_split=None)
    saved, inv = records[key] = _inputs()
    before = deepcopy(saved)
    app = _open(tmp_path)
    state, version = _inspection_key(FICT, "annual", inv["packet_digest"], profile.revision)
    app.session_state[state] = version, _document(inv)
    app.button(key="hp-daily-business").click().run()
    for label in ("Compare annual cash and reinvestment", "Does cash growth survive a cost for share-based compensation?"):
        _widget(app.checkbox, label).check().run()
    _widget(app.number_input, "Fraction counted as a cost (%)").set_value(50).run()
    _widget(app.checkbox, "How long would this cost have to last to change my valuation?").check().run()
    title = "Enterprise value by compensation duration"
    select = "Models where this cost is additional to my saved margin"
    assert _table(app, "Review the incremental cost before repricing")[0][-3:] == ["20.00%", "13.33%", "6.67%"]
    assert not _table(app, title) and not _widget(app.multiselect, select).value
    _widget(app.multiselect, select).set_value(["FICT"]).run()
    _widget(app.number_input, "Flag compensation-related EV declines of at least (%)").set_value(50.).run()
    assert not app.exception and _table(app, title)[0][-2:] == ["66.67%", "Continuing only"]
    weights = "Stock weight reaching the valuation decline"
    assert _table(app, weights)[-1][1:] == ["FICT", "MOCK, SAMP, TEST", "8.58%", "100.00%"]
    assert len(_table(app, "Present cost for FICT")) == 6 and saved == before
    records[key] = _inputs(.3)
    app.run()
    assert not app.exception and not _table(app, title) and not _widget(app.multiselect, select).value
    records[key] = _inputs(.1)
    app.run()
    _widget(app.multiselect, select).set_value(["FICT"]).run()
    _widget(app.number_input, "Flag compensation-related EV declines of at least (%)").set_value(5.).run()
    assert _table(app, title)[0][4] == "Unpriced"
    assert _table(app, weights)[0][1] == "FICT" and _table(app, weights)[-1][-2:] == ["0.00%", "100.00%"]
    assert _table(app, "Present cost for FICT")[-1][-1] == "Unknown"
