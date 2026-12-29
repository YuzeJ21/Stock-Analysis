"""Rate exposure is never inferred from a save made after a price interval began."""
from datetime import datetime, timedelta
import json

from streamlit.testing.v1 import AppTest

from src import holdings_benchmarks
from src.holdings_rate_replay import replay
from src.holdings_sessions import close_time, trailing_sessions
from test_holdings_analytics import _check
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _panel
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_rate_revisions import _append, _versions
from test_holdings_valuation import PEER_NOW, reseal_inventory


def test_strict_cutoff_does_not_fall_back_to_an_older_version_on_a_tie(basket):
    data = _versions(basket)
    ctx = data | {"issuers": {(i.ticker, i.sec_cik): i for i in data["issuers"]}}
    key, saves = next(iter(data["history"].items()))
    starts = [PEER_NOW + timedelta(minutes=m) for m in (0, 5, 6, 7)]
    a, b, c, d = replay(key, saves, ctx, {}, "v1", starts, 100, 0)
    assert a.decline is None and b.decline < 15 < c.decline and c is d
    _append(saves, .07)
    earlier, ambiguous = replay(key, saves, ctx, {}, "v1", starts[1:3], 100, 0)
    assert earlier == b and ambiguous.decline is None and ambiguous.issue


def test_prior_and_current_exposure_use_matching_opening_weights_and_late_saves_stay_out(
        basket, tmp_path, monkeypatch):
    data = _data(basket)
    now = datetime.fromisoformat("2026-11-06T22:00:00+00:00")
    data.update(root=tmp_path, now=now)
    dates = trailing_sessions(now.date(), 85)
    fund = [(d, 100+i%4) for i, d in enumerate(dates)]
    funds = {"SPY": fund}
    for p in data["profile"].positions:
        key = p.identity
        inv = data["inventories"][key]
        data["inventories"][key] = reseal_inventory(json.loads(
            json.dumps(inv).replace(inv["observed_at"], now.isoformat())))
        path = [(day, price*data["checks"][key]["close"]/100) for day, price in fund]
        if p.ticker in ("AAA", "BBB"):
            path[-3] = (dates[-3], path[-3][1]*.9)
        data["checks"][key].update(_check(p, path), filing_success_at=now.isoformat())
    start = close_time(datetime.fromisoformat(dates[-4]).date())
    first = next(iter(data["history"].values()))
    _append(first, .06, minutes=int((start-PEER_NOW).total_seconds()/60))
    monkeypatch.setattr(holdings_benchmarks, "benchmark_review", lambda **kw: (funds, ()))
    app = AppTest.from_function(_panel, default_timeout=20)
    app.session_state.data = data
    app.run()
    for field, value in zip(app.number_input, (100, 0, 15.), strict=True):
        field.set_value(value)
    app.run()
    _widget(app.checkbox, "Which rate sensitivities were visible before the shortfalls?").check().run()
    title = "Were the stocks below fit already sensitive to this shock?"
    rows = _table(app, title)
    assert len(rows) == 21 and rows[-3][:4] == [dates[-3], "2", "0", "0.00%"]
    assert rows[-3][5:8] == ["0.00%", "15.00%", "0.00%"]
    details = _table(app, "Rate sensitivity before "+dates[-3])
    assert details[0][4:] == ["−11.31%", "Below", "−20.20%", "Flagged"]
    assert all(r[5] == "Unmeasured" for r in details[2:])
    select = _widget(app.selectbox, "Inspect the models available before a session")
    select.select(dates[-2]).run()
    assert _table(app, "Rate sensitivity before "+dates[-2])[0][5] == "Flagged"
    select = _widget(app.selectbox, "Inspect the models available before a session")
    select.select(dates[64]).run()
    assert all(r[5] == "Unmeasured" for r in _table(app, "Rate sensitivity before "+dates[64]))
    funds["SPY"] = fund[1:]
    app.run()
    assert not _table(app, title) and _table(app, "Common rate stress on saved DCFs")
