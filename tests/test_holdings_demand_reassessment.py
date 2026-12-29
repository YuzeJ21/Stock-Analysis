"""Reassess the original inputs with comparable, verified pre- and post-filing plans."""
from dataclasses import replace
from datetime import datetime, timedelta
import fcntl
from types import SimpleNamespace

import pytest

from src import holdings_demand_history as history, holdings_hurdle_store as hurdles, holdings_portfolio_tests as journal
from src.holdings_demand_reassessment import _comparison
from src.holdings_growth_review import compare_growth
from src.holdings_private_history import publish_history
from src.personal_research_list import _list_directory
from test_holdings_business_review import _table, _widget
from test_holdings_demand_history import _open, _setup
from test_holdings_growth_review import basket as basket, plans as plans
from test_holdings_valuation import PEER_NOW


def _prior(tmp_path, plans, monkeypatch):
    data, records, _ = _setup(tmp_path, plans, monkeypatch)
    first = records[0]
    issuer, key = data["issuers"][0], first.identity

    def recheck(plan):
        return compare_growth(issuer, plan, data["history"][key], data["inventories"][key], data["checks"][key],
                              data["coverage"][key], data["profile"].as_of, PEER_NOW)

    old, _ = recheck(first)
    report = SimpleNamespace(identity=key, period=SimpleNamespace(end="2026-09-30", accession="direct"),
                             accepted_at=datetime.fromisoformat("2026-10-30T14:00:00Z"))
    event, = journal.load_tests(tmp_path, data["profile"], PEER_NOW)[0].values()
    inputs = {key: history.Demand(-40., 75., 30.)}, {key[0]: (20., 10.)}
    draft = history.draft(event, "2026-10-30", inputs, {key: (old,)}, {key: SimpleNamespace(latest=report)}, PEER_NOW)
    saved = history.save(tmp_path, draft, data["profile"].revision, None, None)
    data["now"] = PEER_NOW + timedelta(seconds=1)
    monkeypatch.setattr(history, "_now", lambda: data["now"])
    return data, records, saved, old, report, recheck


def test_newest_plan_can_fix_earnings_while_creating_a_spending_gap_and_keeps_exact_parent(tmp_path, plans, monkeypatch):
    data, records, item, *_ = _prior(tmp_path, plans, monkeypatch)
    revised = replace(records[0], revenue_m=50., margin_pct=45., saved_at="2026-10-31T01:30:00Z")
    records.append(revised)
    with _list_directory(tmp_path) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        publish_history(fd, hurdles._FILE, hurdles._schema(records), tuple(records))
    original = tuple(records)
    app = _open(tmp_path, data)
    replay = "Replay an earlier demand change"
    _widget(app.selectbox, replay).select(0).run()
    _widget(app.checkbox, "Reassess this shock against the latest plans").check().run()
    assert not app.exception
    select = "My assumptions still apply to"
    assert _widget(app.multiselect, select).value == []
    _widget(app.multiselect, select).select("AAA").run()
    row, = _table(app, "Demand scenario after plan review")
    assert row[1:3] == ["$0.90", "$1.80"] and row[-3:] == ["+$4.00", "−$3.00", "New gap"]
    assert "business inputs alone" in row[3]
    assert len(_table(app, "Operating changes versus revised expectations")) == 2
    save = "Keep reassessed scenario"
    assert _widget(app.button, save).disabled
    _widget(app.checkbox, "I checked these plans and want to keep a separate version").check().run()
    _widget(app.button, save).click().run()
    assert not app.exception
    (parent, child), _ = history.load(tmp_path, data["now"])
    assert parent == item and child.parent == journal.reference(parent)
    assert child.items[0].plan == journal.reference(revised)
    assert child.shock(child.items[0]) == parent.shock(parent.items[0])
    assert tuple(records) == original
    reopened = _open(tmp_path, data)
    _widget(reopened.selectbox, replay).select(0).run()
    assert any("Reviewed version" in c.value and item.saved_at in c.value for c in reopened.caption)
    latest = _table(reopened, "Saved demand shock at the checked close")
    assert latest[0][3] == "$1.80" and latest[0][-1] == "−$3.00"
    for altered in (replace(child, demand=0), replace(child, items=(replace(child.items[0], flow=0.),)),
                    replace(child, items=parent.items)):
        with pytest.raises(ValueError):
            altered.check(parent)


def test_new_quarter_rechecks_original_report_and_rejects_different_exits(tmp_path, plans, monkeypatch):
    data, records, item, base, report, recheck = _prior(tmp_path, plans, monkeypatch)
    current = SimpleNamespace(identity=report.identity, period=SimpleNamespace(end="2026-12-31", accession="later"),
                              accepted_at=datetime.fromisoformat("2027-02-01T14:00:00Z"))
    company = SimpleNamespace(latest=current, reports=[(report.period.end, report, "")])
    line, = item.items
    pair, prior = _comparison(line, item.shock(line), company, (base, [], recheck), records)
    assert prior == report and pair.before == pair.after
    changed = replace(records[0], years=4, saved_at="2026-10-31T01:30:00Z")
    with pytest.raises(ValueError, match="exit dates"):
        _comparison(line, item.shock(line), company, (base, [changed], recheck), records)
    report.period.accession = "amended"
    with pytest.raises(ValueError, match="original filing"):
        _comparison(line, item.shock(line), company, (base, [], recheck), records)
