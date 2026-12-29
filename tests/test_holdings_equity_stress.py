"""Synthetic operating value, debt and dilution. No holding quantities become company shares."""
from decimal import Decimal
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_equity_stress import Capital, bridge
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _panel
from test_holdings_portfolio_valuation import basket as basket

_TITLE = "From enterprise value to assumed common equity"
_WEIGHTS = "Does the capital structure change the flag?"


def test_fixed_claims_amplify_or_buffer_declines_and_never_produce_negative_per_share():
    shock = SimpleNamespace(original=1000., ending=800.)
    debt = bridge(shock, Capital("20", "520", "20", "At filing, common only"))
    assert debt.drop == 40 and debt.flag(40) == "Flagged"
    assert debt.per_share(debt.original) == 25 and debt.per_share(debt.ending) == 15
    cash = bridge(shock, Capital("250.01", "0.01", "100", "Common only"))
    assert cash.capital.net == -250 and cash.drop == 16 and cash.flag(20) == "Below threshold"
    for claim, status in (("800", "Residual exhausted"), ("900", "Residual exhausted"),
                          ("1000", "No starting residual")):
        case = bridge(shock, Capital("0", claim, "123", "Common only"))
        assert case.drop is None and case.per_share(case.ending) is None and case.flag(10) == status
    for invalid in [("", "0", "1", "basis"), ("-5", "10", "1", "basis"), ("1", "2", "0", "basis"),
                    ("1", "2", "50.1", "basis"), ("NaN", "0", "1", "basis"), ("1", "2", "1", "  ")]:
        with pytest.raises(ValueError):
            Capital(*invalid)
    assert bridge(shock, Capital("0", "0", "10", "Common only")).drop == Decimal(20)


def _show(basket):
    app = AppTest.from_function(_panel, default_timeout=15)
    data = _data(basket)
    app.session_state.data = data
    app.run()
    for label, value in [("Increase in WACC (bp)", 150), ("Cut to terminal growth (bp)", 50),
                         ("Flag EV declines of at least (%)", 10.)]:
        _widget(app.number_input, label).set_value(value)
    app.run()
    _widget(app.checkbox, "How does financing stress reach common equity?").check().run()
    assert not app.exception
    return app, data


def _fill(app, name, amounts):
    for w, value in zip([w for w in app.text_input if w.label.startswith(name+" · ")], amounts, strict=True):
        w.input(value)
    app.run()


def test_equity_requires_explicit_basis_and_full_portfolio_weights_and_stays_separate_from_prices(basket):
    app, data = _show(basket)
    _fill(app, "AAA", ("0", "0", "1000", ""))
    assert not _table(app, _TITLE)
    _fill(app, "AAA", ("0", "0", "1000", "Today, common shares"))
    row, = _table(app, _TITLE)
    assert row[0] == "AAA" and row[6] == row[7] and row[8] == "Flagged"
    assert _table(app, _WEIGHTS) == [["Both", "AAA", "15.00%"], ["Unmeasured", "BBB, CCC, DDD", "85.00%"]]
    _fill(app, "BBB", ("9999999999999999", "0", "1000", "Cash sensitivity"))
    assert ["Enterprise only", "BBB", "20.00%"] in _table(app, _WEIGHTS)
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, _WEIGHTS) and _table(app, _TITLE)[0] == row
    data["incomplete"].add(data["profile"].positions[0].identity)
    app.run()
    assert not _table(app, _TITLE) and not any(w.label.startswith("AAA · ") for w in app.text_input)
