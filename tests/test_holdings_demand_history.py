"""Demand assumptions are independent of the owner's positions, plans and research decisions."""
from dataclasses import replace
from datetime import date, timedelta
import fcntl

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_demand_history as history, holdings_hurdle_store as hurdles, holdings_portfolio_tests as journal
from src.holdings_earnings_hurdle import _at_horizon
from src.holdings_private_history import publish_history
from src.personal_research_list import _list_directory
from test_holdings_business_review import _table, _widget
from test_holdings_growth_review import _business_plan, _business_prices_panel, basket as basket, plans as plans
from test_holdings_profile import _add, _load, _save
from test_holdings_valuation import PEER_NOW


def _setup(root, plans, monkeypatch):
    data, records = plans
    data.pop("profile_key")
    for p in data["profile"].positions:
        tracked = _add(root, *p.identity)
    sheet = _save(root, tracked, data["profile"].positions, as_of=data["profile"].as_of, confirmed=True)
    data["profile"] = sheet
    monkeypatch.setattr(journal, "_now", lambda: PEER_NOW.replace(month=8))
    links = tuple(journal.Link(*p.identity, "Supplier", "Revenue falls YoY.", "2026-07-01", "2026-09-30")
                  for p in sheet.positions)
    journal.save_plan(root, sheet.revision, None, "Test demand", "Which plans need a review?", links, "2026-11-10")
    records[:] = [_business_plan(replace(p, saved_at=f"2026-10-29T23:0{i}:00Z"), margin)
                  for i, (p, margin) in enumerate(zip(records, (18., 5., 15.), strict=True))]
    monkeypatch.setattr(history, "_now", lambda: PEER_NOW)
    monkeypatch.setattr(hurdles, "_now", lambda: PEER_NOW)
    with _list_directory(root) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        publish_history(fd, hurdles._FILE, hurdles._schema(records), tuple(records))
    return data, records, tracked


def _open(root, data):
    app = AppTest.from_function(_business_prices_panel, default_timeout=15)
    app.session_state.data = dict(data, root=root)
    app.run()
    _widget(app.checkbox, "Stress operating plans with one shared event").check().run()
    _widget(app.checkbox, "Save or replay a demand scenario").check().run()
    assert not app.exception
    return app


def test_save_reopen_and_recheck_event_without_copying_quotes_or_positions(tmp_path, plans, monkeypatch):
    data, records, tracked = _setup(tmp_path, plans, monkeypatch)
    before = journal.load_tests(tmp_path, data["profile"], PEER_NOW)
    app = _open(tmp_path, data)
    _widget(app.checkbox, "Model one demand change through exposed sales").check().run()
    _widget(app.number_input, "Demand change from plan (%)").set_value(-40.)
    for name, exposed, flow in (("AAA", 75., 30.), ("BBB", 0., -10.)):
        _widget(app.number_input, name+" sales exposed (%)").set_value(exposed)
        _widget(app.number_input, name+" earnings per changed sales dollar (cents)").set_value(flow)
    _widget(app.number_input, "CCC sales exposed (%)").set_value(5.).run()
    _widget(app.checkbox, "Can exit earnings and reinvestment both hold up?").check().run()
    _widget(app.number_input, "AAA operating cash margin (%)").set_value(20.)
    _widget(app.number_input, "AAA exit PP&E (USD millions)").set_value(15.).run()
    assert not app.exception
    confirm = "I reviewed these inputs and missing companies"
    _widget(app.checkbox, confirm).check().run()
    _widget(app.number_input, "AAA exit PP&E (USD millions)").set_value(16.).run()
    assert _widget(app.button, "Save demand scenario").disabled
    _widget(app.checkbox, confirm).check().run()
    _widget(app.button, "Save demand scenario").click().run()
    assert not app.exception
    (item,), revision = history.load(tmp_path, PEER_NOW)
    assert [line.ticker for line in item.items] == ["AAA", "BBB"]
    assert item.items[1].exposed == 0 and item.items[1].margin is None
    path = tmp_path/"outputs/local/personal-research-lists"/history._FILE
    assert path.stat().st_mode & 0o777 == 0o600
    assert all(key not in path.read_text() for key in ('"price":', '"shares":', '"positions":', '"cost_basis":'))
    assert not any(b.label == "Save demand scenario" for b in app.button)

    fresh = _open(tmp_path, data)
    title = "Saved demand shock at the checked close"
    assert not _table(fresh, title)
    _widget(fresh.selectbox, "Replay an earlier demand change").select(0).run()
    rows = _table(fresh, title)
    assert len(rows) == 4 and rows[0][3] == "$0.90" and rows[0][-1] == "−$2.00" and rows[2][-1] == "—"
    assert all(r[4] == r[5] == r[6] != "—" for r in rows)
    assert any("Linked but unknown 65.00%" in t.value for t in fresh.text)
    records[0] = replace(records[0], margin_pct=21.)
    fresh.run()
    assert [r[0] for r in _table(fresh, title)] == ["BBB", "BBB"]
    assert any("operating plan changed" in c.value for c in fresh.caption)
    assert _load(tmp_path, tracked) == data["profile"]
    assert journal.load_tests(tmp_path, data["profile"], PEER_NOW) == before
    assert history.load(tmp_path, PEER_NOW) == ((item,), revision)
    monkeypatch.setattr(history, "_now", lambda: PEER_NOW+timedelta(seconds=1))
    for entry, cache, stale in ((item, None, revision), (replace(item, demand=-33.), (1,), revision),
                                (replace(item, demand=-33.), None, None), (replace(item, event="c"*64), None, revision)):
        with pytest.raises(ValueError):
            history.save(tmp_path, entry, data["profile"].revision, cache, stale)
    assert history.load(tmp_path, PEER_NOW) == ((item,), revision)
    from src.local_profile_recovery import _verify_positions
    assert _verify_positions(tmp_path)[0] == len(data["profile"].history)
    path.write_bytes(path.read_bytes().replace(b'"demand":-40.0', b'"demand":-50.0'))
    with pytest.raises(ValueError):
        _verify_positions(tmp_path)


def test_a_later_close_separates_price_from_time_and_never_substitutes_a_corrected_quote(plans):
    from types import SimpleNamespace
    from src.holdings_demand_replay import _old_cases

    _, records = plans
    plan = replace(records[0], rate=10.)
    earlier, latest = "2026-10-30", "2027-10-29"
    change = SimpleNamespace(plan=plan, end=date(2028, 12, 31), remaining=3, current={"eps": 1, "price_date": latest})
    line = SimpleNamespace(quote=history.quote_ref(30.))
    item = SimpleNamespace(close=earlier)
    check = dict(closes=[(earlier, 30), (latest, 45)], last_split=None)
    old, timed = _old_cases(item, line, change, check)
    final = _at_horizon(45, 1, date.fromisoformat(latest), change.end, 3, plan.rate, plan.low, plan.high)[2]
    assert all(t[1] < a[1] < b[1] for a, t, b in zip(old, timed, final, strict=True))
    for invalid in (dict(closes=[(earlier, 31)]), dict(closes=[(latest, 45)]), dict(last_split="2027-01-02")):
        with pytest.raises(ValueError):
            _old_cases(item, line, change, dict(check, **invalid))
