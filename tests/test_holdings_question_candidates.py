"""Private watchlist checks never add unheld businesses to the portfolio baseline."""
from dataclasses import replace
from decimal import Decimal

import pytest

from src import holdings_question_history as store, holdings_review_ui
from src.holdings_business_question import Answer, Fact
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_question_candidates import exposure
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_explanation_search import _filed_pair
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import review as review
from test_holdings_shared_theses import _shared
from test_holdings_watchlist_fit import _research

pytest_plugins = ("test_holdings_review_ui",)


def test_question_compares_only_selected_alternatives_and_never_rescales_the_remaining_coverage(
        tmp_path, portfolio, review, monkeypatch):
    tracked, checks = portfolio
    other, _, _ = _shared(tmp_path, portfolio, review)
    p = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, p.positions[:2], project_root=tmp_path, as_of=p.as_of)
    a, b = [p.identity for p in p.positions[2:]]
    records, inventories = review
    falling, _ = _filed_pair(portfolio, ({}, {}), lambda facts, _: facts["Revenues"]["units"]["USD"][-1].update(val=180))
    for key, source in ((a, records[KEY]), (b, falling)):
        records[key], inventories[key] = _research(key, source["context"], inventories[KEY]["observed_at"])
        checks[key].update(price_status="stale", filing_success_at=inventories[KEY]["observed_at"])
    loads = []

    def read(warn, issuers, scope, *, history=None):
        keys = [(i.ticker, i.sec_cik) for i in issuers]
        for k in keys:
            if k in (a, b):
                loads.append(k)
            if history is not None:
                history[k] = [records[k]]
        return {k: records[k] for k in keys}, {k: inventories[k] for k in keys}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", read)
    app = _ask(tmp_path, "Did revenue rise YoY?")
    _widget(app.button, "Follow this question privately").click().run()
    _widget(app.checkbox, "Ask the same question about my watchlist").check().run()
    assert not loads
    pick = "Unheld businesses to check"
    _widget(app.multiselect, pick).select(a[0]).run()
    assert loads == [a]
    title = "Business question on the watchlist"
    assert _table(app, title) == [["SAMP", "Rose", "Matches", "FICT", "MOCK", "—"]]
    _widget(app.multiselect, pick).select(b[0]).run()
    assert _table(app, title)[1][0:5] == ["TEST", "Fell", "Counterexample", "MOCK", "FICT"]
    assert len([w for w in app.get("link_button") if "Watchlist 10-Q" in w.proto.label]) == 4
    _widget(app.selectbox, "Reference holding for a hypothetical change").select("MOCK").run()
    _widget(app.number_input, "Portion of MOCK to compare (%)").set_value(50.).run()
    effect = "Exposure to the same reported pattern"
    assert _table(app, effect) == [
        ["SAMP", "34.20%", "31.59%", "65.80%", "0.00%", "+34.20 pp"],
        ["TEST", "34.20%", "31.59%", "31.59%", "0.00%", "0.00 pp"]]
    checks[a]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, title)[0][2] == "Unknown" and not _table(app, effect)
    assert _table(app, "Question coverage")[0][1] == "FICT"
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
    saved, = store.history(tmp_path)[0]
    assert [r.identity for r in saved.results] == [KEY, other]


def test_matching_dates_and_definitions_gate_only_comparable_weights():
    from types import SimpleNamespace
    periods = tuple(SimpleNamespace(period=SimpleNamespace(duration=("quarterly", d))) for d in ("earlier", "later"))
    fact = Fact("revenue", "Revenues", Decimal(10), Decimal(20), True)
    held = Answer(("AAA", "0000000001"), periods, (fact,))
    peer = replace(held, key=("BBB", "0000000002"), facts=(replace(fact, basis="SalesRevenueNet"),))
    alternative = replace(held, key=("CCC", "0000000003"), facts=(replace(fact, after=Decimal(5)),))
    values = {"AAA": Decimal(60), "BBB": Decimal(40)}
    current = {a.key: a for a in (held, peer)}
    assert exposure(values, current, held.key, alternative, Decimal(25)) == (15, 60, 45, 40)
    for candidate in (replace(alternative, reports=periods[::-1]), replace(alternative, issue="Missing"),
                      replace(alternative, facts=peer.facts)):
        with pytest.raises(ValueError):
            exposure(values, current, held.key, candidate, Decimal(25))
