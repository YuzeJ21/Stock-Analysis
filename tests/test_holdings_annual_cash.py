"""Annual cash review with synthetic operating cash and explicit owner adjustments."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src.holdings_annual_cash import CashBasis, revision
from src.holdings_annual_learning import Estimate
from src.holdings_dcf_outcomes import review
from src.holdings_drivers import _inspection_key
from src.sec_operating_drivers import OperatingDrivers
from test_holdings_annual_learning import _change
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_outcomes import _case, _panel, _stamp
from test_holdings_sales_progress import _annual_row, _capture_dcf, pair as pair, sales_pair as sales_pair


def test_negative_cash_and_sales_margin_changes_have_an_exact_tie_and_reconcile():
    basis = CashBasis(Decimal(-3), Decimal(2), ())
    first = Estimate("first", 0, 0, Decimal(100), Decimal("-.1"))
    last = replace(first, amount=Decimal(120), margin=Decimal("-.05"))
    result = revision(first, last, basis)
    assert (result.first, result.sales_only, result.last, result.tie_adjustment) == (-10, -12, -6, -3)
    assert result.scores(basis.net) == (-2, 6, 4)
    assert result.scores(basis.net + result.tie_adjustment) == (-2, 2, 0)
    offset = revision(first, replace(last, amount=Decimal(200)), basis)
    assert offset.tie_adjustment is None and offset.scores(basis.net) == (-10, 10, 0)


def test_disputed_cash_excludes_only_the_cash_comparison(sales_pair):
    args = _case(sales_pair)
    issuer, saves, inventory, check, status, now = args
    saves.append(_change(sales_pair, .2))
    key, version = _inspection_key(issuer, "annual", inventory["packet_digest"], "v")
    drivers = OperatingDrivers(inventory["latest"]["annual"]["source_url"], inventory["observed_at"], "b"*64,
                               (), 0, conflicted_totals=frozenset({"PaymentsToAcquirePropertyPlantAndEquipment"}))
    versions = {}
    item, issue = review(*args, revisions=versions, state={key: (version, drivers)}, revision="v")
    assert not issue and len(versions[issuer.ticker]) == 2 and item.cash is None
    other = deepcopy(sales_pair[2])
    _annual_row(other, "2025-12-31")["fields"]["cash_from_operations"]["value"] = 35
    later = now + timedelta(seconds=5)
    changed = [_stamp(saves[0], later.isoformat()), *saves[1:], _capture_dcf(other)]
    item, issue = review(issuer, changed, inventory, check, status, later, revisions=versions)
    assert not issue and item.cash is None and item.actual == 150 and len(versions[issuer.ticker]) == 2


def test_improved_sales_can_hide_a_worse_cash_estimate_until_owner_adjusts(sales_pair):
    app = AppTest.from_function(_panel, default_timeout=12)
    args = _case(sales_pair)
    args[1].append(_change(sales_pair, .2))
    original = deepcopy(args)
    app.session_state.args = args
    app.run()
    app.checkbox(key="hp-dcf-outcomes").check().run()
    app.checkbox(key="hp-dcf-revisions").check().run()
    _widget(app.checkbox, "Did the sales revision also improve my cash forecast?").check().run()
    title = "Sales and margin changes in the cash forecast"
    assert [r[-2:] for r in _table(app, title)] == [["$26.112", "—"], ["$28.032", "—"], ["$28.032", "—"]]
    assert any("+$4.072" in t.value for t in app.text)
    assert not _table(app, "What explains the cash miss?")
    label = "Add to annual cash after PP&E (USD)"
    _widget(app.number_input, label).set_value(0.).run()
    assert any("Sales estimate · Closer · Cash estimate · Farther" in t.value for t in app.text)
    assert _table(app, "What explains the cash miss?")[1][1:] == ["+$1.968", "−$7.00", "$0.00", "−$5.032"]
    _widget(app.number_input, label).set_value(5.).run()
    assert any("Sales estimate · Closer · Cash estimate · Closer" in t.value for t in app.text)
    assert _table(app, title)[-1][-1] == "$0.032" and app.session_state.args == original
    app.session_state.args = (*args[:4], "Incomplete", args[-1])
    app.run()
    assert not _table(app, title) and not app.number_input
