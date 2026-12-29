"""Tied thresholds, incomplete histories and multi-measure tradeoffs for fictional candidates."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from src.holdings_candidate_coverage import Evidence, frontier, replay, summarize
from src.holdings_candidate_criteria import Criteria
from src.holdings_candidate_history import series, verdict
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import _history, _record
from test_holdings_fundamentals import KEY, _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _open_shortlist, _research, _shared_filing_setup


def test_paired_thresholds_preserve_tradeoffs_and_never_count_an_incomplete_or_fixed_failure():
    data = {name: Evidence(values, (), "") for name, values in {
        "A": (12, -3), "B": (6, 0), "C": (2, 7), "D": (None, 9)}.items()}
    weights = {"A": 30, "B": 20, "C": 40, "D": 10}
    assert frontier(data, (5, 0), set(), weights, 50) == [((6, -3), ("A", "B")), ((2, 0), ("B", "C"))]
    assert frontier(data, (5, 0), {1}, weights, 50) == [((2, 0), ("B", "C"))]
    assert frontier(data, (5, 0), set(), weights, Fraction(5001, 100)) == [((2, 0), ("B", "C"))]
    assert frontier(data, (5, 0), {0, 1}, weights, 50) == []
    assert frontier(data, (5, 0), set(), weights, 91) == []
    assert frontier(data, (5, 0), set(), weights, 90) == [((2, -3), ("A", "B", "C"))]


def test_a_known_failure_is_decisive_even_if_another_period_is_missing():
    recent, prior, _ = series(KEY, _record(_history), _NOW)
    rules = Criteria(("5", "", "", ""), "", _NOW.isoformat())
    first = replace(recent, values=("40.00", *recent.values[1:]))
    earlier = replace(prior, values=("19.00", *prior.values[1:]))
    pairs = [(first, recent), (earlier, prior)]
    assert summarize(pairs, rules, 1).status == "Meets"
    assert summarize(pairs[:1], rules, 2).status == "Unknown"
    assert summarize(pairs, rules, 2).worst == (Decimal("-1.00"),)
    assert summarize(pairs, rules, 2).ends == ((prior.end,),)
    assert summarize(pairs, rules, 3).status == "Below"


def test_pass_can_require_both_improvement_and_a_weaker_holding_without_hiding_misses():
    recent, prior, _ = series(KEY, _record(_history), _NOW)
    rules = Criteria(("5", "", "0", ""), "", _NOW.isoformat())

    def company(period, sales, cash):
        return replace(period, values=(f"{sales:.2f}", None, cash, None))

    new = company(recent, 21, "1.00"), company(recent, 16, "0.00")
    old = company(prior, 19, None), company(prior, 20, "0.00")
    assert replay([new, old], rules) == (("Below", "Below", "Below", "Meets"), [
        ("Holding weakened", "Revenue growth", 1, 5), ("Candidate improved", "Revenue growth", 3, 5)])
    assert verdict(rules, [new, old]) == "Newly meets"
    basis = summarize([new, old], rules, 3)
    assert basis.observed == (-1, 1) and basis.status == "Below" and basis.worst == (None, None)
    assert not frontier({"A": basis}, (5, 0), set(), {"A": 1}, 1)
    assert replay([new], rules) is None
    assert replay([new, (old[0], company(prior, 10, None))], rules)[0][1] == "Unknown"


def test_financials_moves_from_weighted_criteria_to_counts_when_price_evidence_changes(
        tmp_path, portfolio, monkeypatch):
    all_names, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    tracked, checks = portfolio
    profile = save_positions("local", tracked, all_names.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, holding, candidate, other = (p.identity for p in all_names.positions)

    def candidate_results(facts, filings):
        _history(facts, filings)
        rows = facts["Revenues"]["units"]["USD"]
        rows[1]["val"], rows[2]["val"] = 110, 145

    for key, change in ((holding, _history), (candidate, candidate_results), (other, None)):
        records[key] = _research(key, _context(change), stamp)
        checks[key].update(filing_success_at=stamp, last_split=None)
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.multiselect, "Unheld companies to review together").set_value([candidate, other])
    _open_shortlist(app)
    for label in ("Check my research criteria against a holding", "Compare one candidate with every holding"):
        _widget(app.checkbox, label).check()
        _open_shortlist(app)
    _widget(app.text_input, "Minimum gap · Revenue growth").input("5")
    _open_shortlist(app)
    for label in ("Did the business advantage last?", "Which minimums could hold across my portfolio?"):
        _widget(app.checkbox, label).check()
        _open_shortlist(app)
    title = "Coverage of my business criteria"
    assert _table(app, title)[0][2] == "100.00%"
    _widget(app.checkbox, "Does the candidate pass because holdings weakened?").check()
    _widget(app.selectbox, "Consecutive periods required").select(2)
    _widget(app.checkbox, "Set the target by stock weight").check()
    _open_shortlist(app)
    assert _table(app, "Which company changed the comparison?")[0][-4:] == ["Below", "Meets", "Below", "Meets"]
    assert _table(app, "Changes needed for the latest pass")[0] == [
        holding[0], "Candidate improved", "Revenue growth", "+5.00 pp", "−20.00 pp", "+15.00 pp"]
    assert _table(app, "Verified misses against my criteria")[0][-3:] == ["−10.00 pp", "+5.00 pp", "2025-06-30"]
    target = "Cover at least this share of stock value (%)"
    _widget(app.number_input, target).set_value(60.)
    _open_shortlist(app)
    limits = "Which filing limits each threshold?"
    assert _table(app, limits)[0][1:] == ["+5.00 pp", "−10.00 pp", "−15.00 pp", "MOCK · 2025-06-30"]
    _widget(app.number_input, target).set_value(80.)
    _open_shortlist(app)
    assert not _table(app, limits) and any("cannot reach" in c.value for c in app.caption)
    checks[first]["price_status"] = "stale"
    _open_shortlist(app)
    assert not any(x.label == target for x in app.number_input)
    assert _table(app, title)[1][2:] == ["0", "1", "1", "1"]
    assert _widget(app.text_input, "Minimum gap · Revenue growth").value == "5"
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
