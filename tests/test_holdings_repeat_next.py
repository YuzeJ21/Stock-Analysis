"""A lower model path can be consistent with both ranges without firing a private rule."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_repeat_next as watch
from src.holdings_expectations import Expectation
from src.holdings_guidance import Guidance
from src.holdings_sales_pace import compare
from test_holdings_business_review import _table, _widget
from test_holdings_sales_pace import _example, KEY


def _records():
    args = (*KEY, "2025-07-01", "2025-09-30", "Revenues")
    lock = Expectation(*args, "114", "2025-08-03T12:00:00Z", low_usd="105", high_usd="120",
                       review_when="Below", review_usd="109")
    guide = Guidance(*args, "2025-08-01", "110", "115", False, "Fictional outlook.",
                     "https://example.org/original", "2025-08-02T12:00:00Z")
    cut = replace(guide, low="108", high="114", published="2025-08-06", saved_at="2025-08-06T12:00:00Z",
                  source="https://example.org/later")
    return lock, guide, cut


def test_strict_midpoint_remaining_sales_and_closed_review_boundaries():
    case, *args = _example(2)
    pace = compare(case, *args)
    lock, guide, cut = _records()
    revised = Decimal(420)
    item = watch.prepare(case, pace, revised, [lock], [guide, cut], *args)
    assert item.maximum == Decimal("109.99") and item.original == ("Outside overlap", "None")
    assert item.latest == ("Can slip through", "$109.00 to $109.99")
    assert watch.ceiling(case, Decimal("420.01"), Decimal(100)) == 110
    assert watch.ceiling(case, Decimal("220.01"), Decimal(100)) == Decimal("0.01")
    assert replace(item, entry=replace(lock, review_usd="110")).latest == ("Rule covers", "None")
    upper = replace(lock, review_when="Above", review_usd="108")
    assert replace(item, entry=upper).latest == ("Can slip through", "$108.00")
    assert replace(item, entry=replace(lock, review_when="", review_usd="")).latest[0] == "No rule"
    assert item.joint(replace(cut, high="104", low="100"))[0] == "Ranges apart"
    assert item.joint(replace(cut, saved_at="2025-09-30T00:00:00Z"))[0] == "No joint test"
    with pytest.raises(ValueError, match="definition"):
        watch.prepare(case, pace, revised, [lock], [replace(cut, basis="SalesRevenueNet")], *args)
    with pytest.raises(ValueError, match="fourth"):
        full = _example()
        watch.prepare(full[0], compare(*full), revised, [lock], [cut], *full[1:])


def _panel():
    import streamlit as st
    from src.holdings_repeat_next import render

    render(st, **st.session_state.data)


def test_revised_guidance_exposes_blind_interval_then_withdrawal_and_price_hold_do_not_rewrite_history(
        tmp_path, monkeypatch):
    lock, guide, cut = _records()
    records = [guide, cut]
    case, issuer, source, inventory, now = _example(2)
    quotes = {KEY[0]: Decimal(3), "OTHER": Decimal(1)}
    monkeypatch.setattr(watch, "_prices", lambda *_: (quotes, "2025-08-06"))
    monkeypatch.setattr(watch.forecasts, "expectations", lambda _: ((lock,), None))
    monkeypatch.setattr(watch.guidance, "saved_guidance", lambda _: (tuple(records), None))
    app = AppTest.from_function(_panel, default_timeout=12)
    data = dict(root=tmp_path, profile=SimpleNamespace(revision="test"), history={KEY: (source,)},
                context=dict(issuers={KEY: issuer}, checks={}, now=now),
                matches={KEY: (case, compare(case, issuer, source, inventory, now))},
                cases={KEY[0]: SimpleNamespace(inventory=inventory)}, results={KEY[0]: SimpleNamespace(revised=Decimal(420))})
    saved = deepcopy(data)
    app.session_state.data = data
    app.run()
    assert _table(app, watch.TITLE)[0][2:] == ["$109.99", "Outside overlap", "Can slip through", "$109.00 to $109.99"]
    title = "Stock weight by earnings review coverage"
    assert _table(app, title) == [["Can slip through", "FICT", "75.00%"], ["No joint test", "OTHER", "25.00%"]]
    assert _table(app, "Where the review condition leaves room")[-1][-1] == "$109.00 to $109.99"
    assert len(app.get("link_button")) == 3
    assert _widget(app.selectbox, "Trace a next-quarter review rule").value == "FICT"
    records.append(replace(cut, low="", high="", withdrawn=True, saved_at="2025-08-12T00:00:00Z"))
    quotes.clear()
    app.run()
    assert not _table(app, title) and _table(app, watch.TITLE)[0][3:] == ["Outside overlap", "No joint test", "—"]
    assert not any("Can slip through" in w.proto.body for w in app.get("html"))
    assert app.session_state.data == saved and not app.exception
