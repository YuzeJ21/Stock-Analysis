"""Investment exposure uses two matched periods and the entire fictional stock basket."""
from dataclasses import replace
from decimal import Decimal

import pytest

from src import holdings_review_ui
from src.holdings_interim_cash import review as compare
from src.holdings_investment_candidates import difference, exposure, limits
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import KEY
from test_holdings_interim_cash import _cumulative, _sample
from test_holdings_post_earnings import review as review
from test_holdings_review_ui import _NOW, _open
from test_holdings_shared_theses import _shared
from test_holdings_watchlist_fit import _research

pytest_plugins = ("test_holdings_review_ui",)


def test_inclusive_limit_and_strict_breach_preserve_opposite_effects_on_a_partial_history():
    new, old = pair = compare(*_sample(), _NOW)
    alternative = replace(new, spending=Decimal("9")), replace(old, spending=Decimal("4"))
    assert limits(pair, alternative) == (12, 14)
    assert limits(pair, pair) is None
    assert limits(pair, (alternative[0], None)) is None
    assert not limits(pair, (replace(new, operations=Decimal(0)), alternative[1]))
    assert difference(pair, (new, replace(old, period=replace(old.period, start="2024-01-02")))) == "Earlier dates differ"
    facts = old.period.facts.copy()
    facts["cash_from_operations"] = replace(facts["cash_from_operations"], definition=("other", "cash"))
    assert difference(pair, (new, replace(old, period=replace(old.period, facts=facts)))) == "Earlier definitions differ"
    values = {"AAA": Decimal(60), "BBB": Decimal(40)}
    a, b = ("AAA", "1"), ("BBB", "2")
    held = {a: pair, b: (new, None)}
    candidate = (alternative[0], replace(old, spending=Decimal("21")))
    assert exposure(values, held, a, candidate, Decimal(50), 20) == ([(60, 30, -30), (0, 30, 30)], 40, 30)
    with pytest.raises(ValueError):
        exposure(values, held, b, candidate, Decimal(50), 20)


def test_selected_watchlist_company_changes_both_windows_without_touching_held_records(
        tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    other, _, _ = _shared(tmp_path, portfolio, review, change=_cumulative)
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, sheet.positions[:2], project_root=tmp_path, as_of=sheet.as_of)
    candidate = sheet.positions[2].identity
    records, inventories = review
    stamp = inventories[other]["observed_at"]
    records[KEY], inventories[KEY] = _research(KEY, records[KEY]["context"], stamp)

    def lower(facts, filings):
        _cumulative(facts, filings)
        rows = facts["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"]
        rows[2].update(val=9)
        rows[-1].update(val=5)

    from test_holdings_explanation_search import _filed_pair
    saved, _ = _filed_pair(portfolio, ({}, {}), lower)
    records[candidate], inventories[candidate] = _research(candidate, saved["context"], stamp)
    checks[candidate].update(price_status="stale", filing_success_at=stamp)
    loads = []

    def read(warn, issuers, scope, *, history=None):
        keys = [(i.ticker, i.sec_cik) for i in issuers]
        for k in keys:
            if k not in (KEY, other):
                loads.append(k)
            if history is not None:
                history[k] = [records[k]]
        return {k: records[k] for k in keys}, {k: inventories[k] for k in keys}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", read)
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "How much operating cash went to investment?").check().run()
    _widget(app.number_input, "Review PP&E above this share of operating cash (%)").set_value(12).run()
    _widget(app.checkbox, "Would a watchlist company reduce exposure in both periods?").check().run()
    assert not loads
    _widget(app.selectbox, "Compare cumulative spending with").select("SAMP").run()
    assert loads == [candidate]
    title = "Investment share across both filing periods"
    assert _table(app, title)[1] == ["MOCK", "14.29%", "7.14%", "26.67%", "12.00%", "12% to 14%"]
    _widget(app.selectbox, "Reference holding for spending exposure").select("MOCK").run()
    _widget(app.number_input, "Share of MOCK to compare with SAMP (%)").set_value(50.).run()
    effect = "Spending exposure in both periods"
    assert [r[1:] for r in _table(app, effect)] == [["68.41%", "34.20%", "−34.20 pp"]] * 2
    assert any("31.59% stays outside" in c.value for c in app.caption)
    checks[candidate]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, effect) and _table(app, "Cumulative investment by holding")
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
