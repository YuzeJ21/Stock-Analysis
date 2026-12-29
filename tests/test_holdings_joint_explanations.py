"""An independent oracle for joined forecast ranges and the owner-facing investigation workflow."""
from dataclasses import replace
from datetime import timedelta
from itertools import combinations, product

from src import holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_joint_explanations import connected, solve
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import KEY
from test_holdings_prediction_alignment import _plan
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def _possible(options, pin, results):
    """Enumerate only tiny synthetic examples. Each selected set needs a common value per figure."""
    for sides in product((0, 1), repeat=len(options)//2):
        picked = tuple(2*i+s for i, s in enumerate(sides))
        if pin is not None and pin not in picked:
            continue
        levels = {k for i in picked for k in options[i]}
        for key in levels:
            bands = [options[i][key] for i in picked if key in options[i]]
            if key in results:
                bands.append((results[key], results[key]))
            if max(x[0] for x in bands) > min(x[1] for x in bands):
                break
        else:
            yield picked


def test_every_pair_can_fit_while_both_sides_of_a_question_lead_to_contradictions():
    bands = [(10, 12), (20, 25), (10, 12), (35, 45), (20, 25), (35, 45)]
    options = [{"sales": gap} for gap in bands]
    for a, b in combinations(range(3), 2):
        assert solve(options[2*a:2*a+2]+options[2*b:2*b+2], {}).example
    answer = solve(options, {})
    assert not answer.example and len(answer.conflicts) == 2
    for path in answer.conflicts:
        assert len(path) >= 3 and path[-1] == path[0] ^ 1
        for a, b in zip(path, path[1:]):
            left, right = bands[a], bands[b ^ 1]
            assert left[0] > right[1] or left[1] < right[0]


def test_indirect_constraints_shared_endpoints_known_amounts_and_owner_choices_match_enumerated_possibilities():
    options = [{"x": (0, 2)}, {"x": (6, 9)},
               {"x": (2, 3), "y": (-7, -1)}, {"x": (4, 7), "y": (2, 4)},
               {"y": (-2, 0), "z": (11, 12)}, {"y": (1, 2), "z": (14, 16)},
               {"z": (5, 15)}, {"z": (16, 19)}]
    for results in ({}, {"x": 2}, {"z": 16}, {"y": -1, "z": 14}, {"x": 0}):
        for pin in [None, *range(len(options))]:
            expected = list(_possible(options, pin, results))
            answer = solve(options, results, pin)
            if expected:
                assert answer.example in expected and not answer.conflicts
                assert set(answer.forced) == set.intersection(*map(set, expected))
            else:
                assert not answer.example and answer.conflicts


def test_only_equivalent_levels_connect_even_if_the_ticker_and_quarter_end_match():
    a = _plan(KEY, ENTRY.start, ENTRY.end, BEFORE)
    link, = a.links
    second = replace(link, ticker="MOCK", sec_cik="0000005678")
    b = replace(a, event="Demand", links=(link, second), predictions=a.predictions*2, opening=("One", "Two"))
    c = replace(a, event="Volume", links=(second,))
    different = replace(c, predictions=(replace(c.predictions[0], basis="SalesRevenueNet"),))
    shifted = replace(c, links=(replace(second, start="2025-07-02"),))
    plans = {journal.reference(p): p for p in (a, b, c, different, shifted)}
    assert tuple(connected(a, plans)) == tuple(plans)[:3]


def test_open_investigations_check_actuals_and_inspect_an_impossible_pin_without_changing_any_judgment(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    plans = []
    for index, (name, lo, high) in enumerate((("Orders", "100", "110"), ("Pricing", "110", "116"),
                                              ("New stores", "101", "117"))):
        plan = replace(_plan(first, ENTRY.start, ENTRY.end, BEFORE+timedelta(days=index)), event=name,
                       review_by=f"2025-11-0{index+5}", predictions=(Predictions("Revenues", lo, high, "125", "135"),))
        journal._append(tmp_path, profile.revision, journal.load_tests(tmp_path, profile, _NOW)[2],
                        lambda fd, now: (plan, plan))
        plans.append(plan)
    original = journal.load_tests(tmp_path, profile, _NOW)
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-05 ET").click().run()
    title = "One compatible combination"
    assert not _table(app, title)
    _widget(app.checkbox, "Can all linked investigations fit together?").check().run()
    assert [row[1] for row in _table(app, title)] == ["Either"]*3
    assert _table(app, "Levels for this combination")[0][-2:] == ["Only 110", "—"]
    _widget(app.checkbox, "Require agreement with verified results so far").check().run()
    assert [row[1] for row in _table(app, title)] == ["Alternative only"]*3
    assert _table(app, "Levels for this combination")[0][-1] == "130"
    _widget(app.selectbox, "Keep one explanation fixed").select(0).run()
    assert not _table(app, title)
    assert _table(app, "Why the explanations conflict")[0][-2:] == ["Filed · 130", "1 · Alternative"]
    portfolio[1][first]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, "Why the explanations conflict")
    assert [row[1] for row in _table(app, title)] == ["Original only"]*3
    _widget(app.selectbox, "Reopen a linked investigation").select_index(2).run()
    _widget(app.button, "Inspect the saved test").click().run()
    assert not app.exception and _widget(app.selectbox, "Portfolio test").value == journal.reference(plans[2])
    assert journal.load_tests(tmp_path, profile, _NOW) == original
