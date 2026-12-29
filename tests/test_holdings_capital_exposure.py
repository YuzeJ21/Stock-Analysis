"""Current stock exposure to changing DCF assumptions over two explicit capital reviews."""
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_capital_history as store
from src.holdings_capital_exposure import contributions, decompose, evaluate
from src.holdings_dcf_progress import verified_dcf
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _panel
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_rate_revisions import _versions, PEER_NOW


def test_overlapping_changes_split_credit_keep_unknown_crosses_unassigned_and_reconcile():
    need_all = decompose((False,)*7+(True,))
    assert need_all.contributions == (Fraction(1, 3),)*3
    offset = decompose((False, True, False, False)*2)
    assert offset.contributions == (Fraction(1, 2), Fraction(-1, 2), 0)
    gap = decompose((True, None, True, True, True, True, True, False))
    assert gap.contributions == () and gap.status == "Cleared"
    assert not decompose((None,)+(True,)*7)
    matched = {k: (r, None, None) for k, r in zip("ABC", (need_all, offset, gap), strict=True)}
    values = dict(zip("ABCD", map(Decimal, ("30", "20", "15", "35")), strict=True))
    assert contributions(values, matched) == (20, 0, 10, -15)


def _prepare(basket):
    data = _versions(basket)
    data["root"] = None
    ctx = dict(data, issuers={(i.ticker, i.sec_cik): i for i in data["issuers"]})
    rows, cases = [], {}
    for i, (key, saves) in enumerate(list(data["history"].items())[:2]):
        latest, issue = verified_dcf(key, saves, ctx, {}, "v1")
        assert latest and not issue
        cases[key[0]] = latest
        for j, save in enumerate(saves):
            reviewed = PEER_NOW + timedelta(minutes=5*j, seconds=i+1)
            rows.append(store.Entry(*key, latest.annual.end, save["snapshot_id"], save["snapshot_sha256"],
                                    save["saved_at"], "0", "0", "100", "Common only", reviewed.isoformat()))
    return data, ctx, tuple(sorted(rows, key=lambda r: r.saved_at)), cases


def test_cutoff_uses_last_review_for_each_name_without_substituting_a_missing_model(basket):
    data, context, rows, cases = _prepare(basket)
    def run():
        return evaluate(rows, cases, data["history"], context, {}, data["profile"],
                        PEER_NOW+timedelta(minutes=1), 100, 0, 15.)
    matched = run()
    assert [r.status for r, _, _ in matched.values()] == ["Newly flagged", "Below both"]
    assert matched["AAA"][0].contributions == (0, 1, 0)
    data["history"][rows[0].identity].pop(0)
    assert set(run()) == {"BBB"}


def test_owner_can_trace_each_mixed_case_at_a_constant_stock_mix(tmp_path, basket, monkeypatch):
    data, _, rows, _ = _prepare(basket)
    data["root"] = tmp_path
    monkeypatch.setattr(store, "history", lambda root: (rows, None))
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = data
    app.run()
    for label, amount in (("Increase in WACC (bp)", 100), ("Cut to terminal growth (bp)", 0),
                          ("Flag EV declines of at least (%)", 15.)):
        _widget(app.number_input, label).set_value(amount)
    app.run()
    _widget(app.checkbox, "How does financing stress reach common equity?").check().run()
    _widget(app.checkbox, "What changed my portfolio’s exposure to financing stress?").check().run()
    _widget(app.selectbox, "Earlier capital reviews through (UTC)").select(rows[1].saved_at).run()
    assert any("Unmeasured · 65.00%" in t.value for t in app.text)
    effects = _table(app, "Why the flagged weight changed")
    assert effects[1][-1] == effects[-1][-1] == "+15.00 pp"
    assert len(_table(app, "What would change the flag for AAA?")) == 8
    data["checks"][rows[0].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, "Why the flagged weight changed")
