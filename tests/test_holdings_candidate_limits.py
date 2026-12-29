"""Check overlapping dependencies jointly on synthetic positions without applying the scenario."""
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from src import holdings_hypothesis_store as store, holdings_review_ui
from src.holdings_candidate_limits import solve
from src.holdings_drivers import _displayed_evidence
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_replacement_history import breaches, history as price_history, limits
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _open_shortlist, _research, _shared_filing_setup


def test_exact_single_size_survives_when_both_limits_bind_and_unknowns_change_the_answer():
    values = dict(A=Decimal("50.1"), B=Decimal("20.04"), C=Decimal("30.06"))
    groups = (("A", "B", "B"), ("B", "C"))
    fixed = solve(values, "A", groups, (False, True), 60)
    assert fixed.possible == fixed.certain and fixed.certain.label == "20.00%"
    uncertain = solve(values, "A", groups, (None, None), 60)
    assert uncertain.possible.label == "20.00% to 100.00%" and not uncertain.certain.possible
    assert "Must be unlinked" in uncertain.sensitivity(0) and "narrows" in uncertain.sensitivity(1)
    assert not solve(values, "A", groups, (False, True), Decimal("59.99")).possible.possible
    assert solve(values, "A", groups, (None, None), 100).certain.label == "0.01% to 100.00%"
    assert not solve(values, "A", groups, (False, False), 0).possible.possible


def test_inward_rounding_preserves_only_feasible_hundredths_of_a_percent():
    values = dict(A=30, B=40, C=30)
    result = solve(values, "A", [("A", "B"), ("C",)], (False, True), 60)
    assert result.possible.label == "33.34% to 100.00%"
    assert solve(values, "A", [("B", "C")], (True,), 80).possible.label == "0.01% to 33.33%"
    assert not solve(values, "A", [("B", "C")], (True,), 70).possible.possible
    with pytest.raises(ValueError):
        solve(values, "A", [("OLD", "B")], (None,), 70)


def test_common_range_accounts_for_the_changing_total_and_a_single_intermediate_breach():
    prices = [100] * 22
    prices[8] = 200
    basket = dict(A=50, B=20, C=30)
    closes = price_history(_DAYS, prices, [basket]*22, "A")
    groups = ({"A", "B"}, {"B", "C"})
    args = closes, "A", groups, (False, None), Decimal(60)
    loose, strict = limits(*args)
    assert loose[1].label == loose[2].label == "20.00% to 100.00%"
    assert strict[1] == solve(basket, "A", groups, (False, True), 60).certain
    assert strict[1].label == "20.00%" and not strict[2].possible
    assert strict[2].high == 1428 and strict[4][1:] == (_DAYS[8], 1)
    first, absent, present = breaches(*args, Fraction(1, 5))
    assert first[-1] == absent[-1] == []
    assert present[2:] == (60, _DAYS[8], Fraction(7000, 110), [_DAYS[8]])
    assert closes[8].exposure("A", groups[0], False, Fraction(1, 8)) == 60


def test_hypothetical_candidate_can_ease_one_dependency_only_by_overloading_another(
        tmp_path, portfolio, monkeypatch):
    whole, original, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    tracked, checks = portfolio
    profile = save_positions("local", tracked, whole.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    _, second, third, candidate = (p.identity for p in whole.positions)
    notes = {first: _summary("Capital spending grew."), second: _summary("Data center demand grew."),
             third: _summary("Capital spending fell.")}
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    question = original[0][0].question
    evidence = _displayed_evidence(question, notes, notes)
    monkeypatch.setattr(store, "_now", lambda: _NOW - timedelta(days=1))
    links = tuple(store.HypothesisLink(*key, "Provider.", "Revenue falls YoY.", evidence[key])
                  for key in (second, third))
    store.save_hypothesis(tmp_path, question, "New providers.", links, profile_revision=profile.revision,
                          revision=original[1])
    history = store.load_hypotheses(tmp_path)
    for k in (third, candidate):
        records[k] = _research(k, _context(_linked_quarters), stamp)
        checks[k].update(last_split=None, filing_success_at=stamp)
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.selectbox, "Unheld company to compare").select(candidate)
    _open_shortlist(app)
    _widget(app.checkbox, "Check my research criteria against a holding").check()
    _open_shortlist(app)
    _widget(app.selectbox, "Holding to use as the reference").select(third)
    _open_shortlist(app)
    _widget(app.text_input, "Minimum gap · Revenue growth").input("0")
    _widget(app.text_input, "Maximum shared exposure (% of stock value, optional)").input("65")
    _open_shortlist(app)
    _widget(app.checkbox, "Check several dependencies against the same limit").check()
    _open_shortlist(app)
    stamps = [history[0][i].saved_at for i in (0, 2)]
    _widget(app.multiselect, "Focus on a shared business assumption").set_value(stamps)
    _open_shortlist(app)
    title = "Replacement sizes within every exposure limit"
    assert not _table(app, title)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check()
    _open_shortlist(app)
    assert _table(app, title)[0] == ["TEST", "Meets criteria", "38.09% to 100.00%", "None", "Depends on links"]
    assert _table(app, "Where the exposure limits conflict")[0][4] == "0.01% to 33.30%"
    _widget(app.selectbox, "TEST · 1. Check equipment demand.").select("Assume linked")
    _widget(app.selectbox, "TEST · 2. New providers.").select("Assume unlinked")
    _open_shortlist(app)
    assert _table(app, title)[0][-1] == "No common size"
    _widget(app.selectbox, "TEST · 1. Check equipment demand.").select("Assume unlinked")
    _open_shortlist(app)
    assert _table(app, title)[0][-1] == "Same range"
    checks[candidate]["closes"][8] = (_DAYS[8], 60)
    _widget(app.checkbox, "Check these sizes across 22 closes").check()
    _open_shortlist(app)
    ranges = "Replacement sizes across 22 closes"
    earlier, = _table(app, ranges)
    assert earlier[1] == _table(app, title)[0][2] and earlier[2] != earlier[1]
    assert earlier[3].startswith(_DAYS[8]) and "New providers" in earlier[3]
    _widget(app.number_input, "Inspect a percentage of SAMP replaced by TEST (%)").set_value(50.)
    _open_shortlist(app)
    detail = "Concentration at the selected replacement size"
    assert _table(app, detail)[1][4:] == [_DAYS[8], _DAYS[8], "1"]
    checks[candidate]["closes"].pop(8)
    _open_shortlist(app)
    assert not _table(app, ranges) and not _table(app, detail) and _table(app, title)
    assert any("22 matching closes" in c.value for c in app.caption)
    checks[third]["price_status"] = "stale"
    _open_shortlist(app)
    assert not _table(app, title) and _table(app, "Research criteria relative to SAMP")
    assert store.load_hypotheses(tmp_path) == history
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
