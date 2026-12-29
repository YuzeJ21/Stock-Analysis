"""Lock only the owner's capital inputs under the exact verified local scenario."""
from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_capital_history as store
from src.holdings_dcf_progress import verified_dcf
from src.holdings_equity_stress import Capital
from src.local_profile_recovery import _verify_positions
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _panel
from test_holdings_earnings_hurdle import _private_setup
from test_holdings_equity_stress import _fill, _TITLE
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_sales_progress import _capture_dcf

_VALUES = ("250", "420", "1000", "At the annual filing, including minority claims")


def _setup(tmp_path, basket, monkeypatch):
    data = _data(basket)
    issuer = data["issuers"][0]
    key = issuer.ticker, issuer.sec_cik
    model = data["history"][key][0]["context"]
    profile, clock, saved, capture = _private_setup(tmp_path, monkeypatch, issuer, model, "2026-10-29", data["now"])
    data.update(root=tmp_path, profile=profile, issuers=(issuer,), history={key: [saved]})
    monkeypatch.setattr(store, "_now", lambda: clock[0])
    context = dict(data, issuers={key: issuer})
    case, issue = verified_dcf(key, [saved], context, {}, profile.revision)
    assert case and not issue
    return data, context, case, clock, capture


def test_revisions_pin_the_exact_model_hold_stale_submits_and_check_recovery(tmp_path, basket, monkeypatch):
    data, context, case, clock, capture = _setup(tmp_path, basket, monkeypatch)
    profile = data["profile"]
    key = profile.positions[0].identity
    initial = Capital(*_VALUES)
    revised = Capital("300", "420", "1100", "More cash and shares")

    def write(capital, revision, **changes):
        return store.save(tmp_path, key, capital, case, context, {}, changes.get("sheet", profile.revision),
                          changes.get("monitor"), revision)

    first = write(initial, None)
    assert first.matches(key, case) and first.capital == initial
    revision = store.history(tmp_path)[1]
    clock[0] += timedelta(minutes=1)
    for version, fields in [(None, {}), (revision, {"sheet": "changed"}), (revision, {"monitor": (1,)})]:
        with pytest.raises(ValueError):
            write(revised, version, **fields)
    with pytest.raises(ValueError):
        write(initial, revision)
    second = write(revised, revision)
    assert store.history(tmp_path)[0] == (first, second)
    assert _verify_positions(tmp_path)[0] == len(profile.history)
    revision = store.history(tmp_path)[1]
    clock[0] += timedelta(minutes=1)
    capture(_capture_dcf(data["history"][key][0]["context"], .25)["context"])
    with pytest.raises(ValueError):
        write(initial, revision)
    assert store.history(tmp_path)[0] == (first, second)
    path = tmp_path/"outputs/local/personal-research-lists"/store._FILE
    raw = path.read_bytes()
    assert all(x not in raw for x in (b"market_price", b"cost_basis", b"wacc", b"projected_fcfs", b"price_url"))
    path.write_bytes(raw.replace(b"More cash", b"Less cash"))
    with pytest.raises(ValueError):
        _verify_positions(tmp_path)


def _open(data):
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = data
    app.run()
    for label, value in [("Increase in WACC (bp)", 150), ("Cut to terminal growth (bp)", 50),
                         ("Flag EV declines of at least (%)", 10.)]:
        _widget(app.number_input, label).set_value(value)
    app.run()
    _widget(app.checkbox, "How does financing stress reach common equity?").check().run()
    assert not app.exception
    return app


def test_recall_is_explicit_and_never_moves_silently_to_another_scenario(tmp_path, basket, monkeypatch):
    data, _, _, clock, capture = _setup(tmp_path, basket, monkeypatch)
    app = _open(data)
    _fill(app, "AAA", _VALUES)
    original = _table(app, _TITLE)
    assert original and store.history(tmp_path) == ((), None)
    _widget(app.button, "AAA · Save initial capital assumptions").click().run()
    row, = store.history(tmp_path)[0]
    assert row.capital == Capital(*_VALUES)
    app = _open(data)
    assert not _table(app, _TITLE)
    _widget(app.selectbox, "AAA · Recall a version on this model").select_index(0).run()
    assert _table(app, _TITLE) == original
    clock[0] += timedelta(minutes=1)
    data["now"] = clock[0]
    records = data["history"][row.identity]
    records.insert(0, capture(_capture_dcf(records[0]["context"], .3)["context"]))
    app = _open(data)
    assert not _table(app, _TITLE) and not any("Recall a version" in w.label for w in app.selectbox)
    assert any("another model" in w.value for w in app.caption)
