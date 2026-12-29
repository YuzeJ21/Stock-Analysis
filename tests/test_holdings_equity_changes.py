"""Two dated enterprise models and two independent owner capital structures."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from src import holdings_capital_history as store
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_dcf_progress import verified_dcf
from src.holdings_equity_changes import attribute, changes
from src.holdings_equity_stress import Capital
from test_holdings_business_review import _table, _widget
from test_holdings_capital_history import _setup, _open, _VALUES
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_sales_progress import _capture_dcf, pair as pair, sales_pair as sales_pair


def test_change_decomposition_reconciles_both_orders_and_reverses_sign():
    a = Capital("10", "50", "10", "Earlier")
    b = Capital("30", "40", "20", "Later")
    row = attribute((100, 120, 110, 140), a, b)
    assert row.sales == Decimal("1.875") and row.inputs == Decimal("1.125")
    assert row.opening == 6 and row.closing == Decimal("6.5")
    reverse = attribute((140, 110, 120, 100), b, a)
    keys = ("sales", "inputs", "extra_assets", "claims", "share_count")
    assert all(getattr(row, k) == -getattr(reverse, k) for k in keys)
    assert sum(getattr(row, k) for k in keys) == row.closing-row.opening
    assert attribute((40, 120, 110, 140), a, b) is None


def test_new_annual_basis_replays_both_paths_and_requires_old_capital_before_filing(sales_pair):
    issuer, before, after = sales_pair
    key = issuer.ticker, issuer.sec_cik
    saves = [_capture_dcf(after, .3), _capture_dcf(before, .2)]
    inv = after["filing_inventory"]
    now = _utc_timestamp(inv["observed_at"])
    check = dict(filing_status="checked", filing_success_at=inv["observed_at"])
    context = dict(issuers={key: issuer}, inventories={key: inv}, checks={key: check}, coverage={key: "Checked"},
                   incomplete=set(), now=now)
    latest, issue = verified_dcf(key, saves, context, {}, "sheet")
    assert latest and not issue

    def record(s):
        end = s["context"]["filing_inventory"]["latest"]["annual"]["period_end"]
        return store.Entry(*key, end, s["snapshot_id"], s["snapshot_sha256"], s["saved_at"],
                           "0", "0", "10", "Common", s["saved_at"])

    last, first = map(record, saves)
    def compare(old=first, versions=saves):
        return changes(old, last, latest, versions, context, {}, "sheet", 100, 20)
    _, base, stressed = compare()
    assert base.sales > 0 and base.inputs > 0 and base.share_count == 0
    assert stressed.sales < base.sales and stressed.inputs < base.inputs
    assert base.closing/base.opening == pytest.approx(Decimal("1.875"))
    assert not compare(replace(first, saved_at=latest.filing["accepted_at"]))
    assert not compare(replace(first, snapshot_id="e"*64))
    assert not compare(versions=saves[:1])


def test_review_needs_share_basis_confirmation_and_the_two_original_saves(tmp_path, monkeypatch, basket):
    data, context, case, clock, capture = _setup(tmp_path, basket, monkeypatch)
    profile = data["profile"]
    key = profile.positions[0].identity
    store.save(tmp_path, key, Capital(*_VALUES), case, context, {}, profile.revision, None, None)
    clock[0] += timedelta(minutes=1)
    data["now"] = context["now"] = clock[0]
    saves = data["history"][key]
    saves.insert(0, capture(_capture_dcf(saves[0]["context"], .25)["context"]))
    latest, issue = verified_dcf(key, saves, context, {}, profile.revision)
    assert latest and not issue
    store.save(tmp_path, key, Capital("240", "410", "1020", "Revised common"), latest, context, {},
               profile.revision, None, store.history(tmp_path)[1])
    title = "What changed common value per share?"
    app = _open(data)
    _widget(app.checkbox, "Why did my saved value per assumed share change?").check().run()
    assert not _table(app, title)
    _widget(app.checkbox, "Both assumptions use comparable common shares on the same split basis").check().run()
    rows = _table(app, title)
    assert rows[1] == ["Annual sales base", "$0.00", "$0.00"]
    assert rows[2][1].startswith("+$") and rows[5][1].startswith("−$")
    saves.pop()
    app.run()
    assert not _table(app, title) and any("Cannot reconcile" in w.value for w in app.warning)
