"""Exact gaps and the private forecast-preview boundary on fictional companies."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_forecast_feasibility import context, intervals
from src.holdings_joint_explanations import connected
from src.holdings_joint_rule_review import _status
from src.holdings_prediction_alignment import _matching
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_prediction_alignment import _plan
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_a_single_shared_amount_is_preserved_without_filling_a_gap_or_rounding_a_large_value():
    a = Decimal("9999999999999990.00")
    b = a + Decimal("0.01")
    options = [{"x": (a-5, a)}, {"x": (b, b+1)}, {"x": (a, b)}, {"x": (b+2, b+3)}]
    assert intervals(options, "x", {}) == ((a, a), (b, b))
    bridge = [{"x": (a-1, b)}, {"x": (b, b+1)}]
    assert intervals(bridge, "x", {}) == ((a-1, b+1),)


def test_point_in_a_third_company_can_remove_one_or_both_disjoint_regions():
    options = [{"x": (10, 30), "y": (0, 4)}, {"x": (70, 90), "y": (8, 10)},
               {"y": (3, 6), "z": (-10, -5)}, {"y": (7, 10), "z": (1, 2)}]
    assert intervals(options, "x", {}) == ((10, 30), (70, 90))
    assert intervals(options, "x", {"z": -5}) == ((10, 30),)
    assert intervals(options, "x", {"z": 2}) == ((70, 90),)
    assert not intervals(options, "x", {"z": 0})
    assert not intervals(options, "x", {"z": 2, "y": 3})


def test_revenue_point_does_not_constrain_a_margin_or_another_accounting_definition():
    draft = replace(ENTRY, basis="Revenues")
    plan = _plan((draft.ticker, draft.sec_cik), draft.start, draft.end, BEFORE)
    other = replace(plan.links[0], ticker="MOCK", sec_cik="0000005678", test="Operating margin rises YoY.")
    plan = replace(plan, links=(plan.links[0], other), opening=("A", "B"), predictions=plan.predictions*2)
    row = replace(draft, ticker=other.ticker, sec_cik=other.sec_cik)
    for link, basis in ((other, "Revenues"), (replace(other, test="Revenue falls QoQ."), "SalesRevenueNet")):
        item = replace(plan, links=(plan.links[0], link))
        plans = {journal.reference(item): item}
        _, _, fixed = context(plans, tuple(_matching(plans, draft)), draft, [replace(row, basis=basis)], _NOW)
        assert not fixed


def test_joint_gap_requires_a_single_alternative_across_the_whole_pair_and_exact_rule_limits():
    plan = _plan((ENTRY.ticker, ENTRY.sec_cik), ENTRY.start, ENTRY.end, BEFORE)
    link = replace(plan.links[0], ticker="MOCK", sec_cik="0000005678", test="Net income falls YoY.")
    other = Predictions("NetIncomeLoss", "-6", "0", "-8", "-6")
    plan = replace(plan, links=(*plan.links, link), predictions=(*plan.predictions, other), opening=("A", "B"))
    ref = journal.reference(plan)
    levels = connected(plan, {ref: plan})
    x, y = levels[ref]
    revenue = replace(ENTRY, basis="Revenues", usd="105", review_when="Above", review_usd="125",
                      low_usd="101", high_usd="120")
    income = replace(ENTRY, ticker=link.ticker, sec_cik=link.sec_cik, usd="0", review_when="Below", review_usd="-6")
    rules = {x: revenue, y: income}
    message, amounts = _status(levels, ref, rules, False)
    assert "quiet" in message and amounts == {x: 125, y: -6}
    assert not any(row.test_result(amounts[k]) for k, row in rules.items())
    assert _status(levels, ref, rules, True)[0].startswith("No alternative")
    for k, threshold in ((x, "124.99"), (y, "-5.99")):
        edited = {**rules, k: replace(rules[k], review_usd=threshold)}
        message, amounts = _status(levels, ref, edited, False)
        assert "triggers" in message and edited[k].test_result(amounts[k])
    # The second company alone can disprove the original while the first fits both sides.
    wider = replace(plan, predictions=(Predictions("Revenues", "100", "130", "100", "110"), other))
    mapped = connected(wider, {journal.reference(wider): wider})
    assert "triggers" in _status(mapped, journal.reference(wider), rules, False)[0]
    assert "quiet" in _status(mapped, journal.reference(wider), {x: revenue}, False)[0]


def test_draft_rechecks_an_indirect_investigation_then_keeps_the_owner_amount_after_a_new_preview(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    ids = tuple(p.identity for p in profile.positions)
    second, third = ids[1:3]
    period = "2027-01-01", "2027-03-31"
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    forecasts._save(tmp_path, ids, None, third, *period, "Revenues", "130",
                    review_when="Above", review_usd="125")

    def add(a, b, days):
        template = _plan(a, *period, _NOW-timedelta(days=days))
        links = template.links + (replace(template.links[0], ticker=b[0], sec_cik=b[1]),)
        version = journal.load_tests(tmp_path, profile, _NOW)[2]
        item = replace(template, event=f"Volumes at {a[0]}", links=links, opening=("A", "B"),
                       predictions=(template.predictions[0], Predictions("Revenues", "100", "110", "125", "135")))
        journal._append(tmp_path, profile.revision, version, lambda fd, now: (item, item))

    add(first, second, 2)
    app = _open(tmp_path)
    _section(app, "Financials")

    def run(label=None):
        if label:
            _widget(app.button, label).click()
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    app.selectbox(key="hp-expectation-issuer").select(first)
    run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    _widget(app.text_input, "My expectation in full USD").input("106")
    _widget(app.text_input, "Lowest expected USD").input("100")
    _widget(app.text_input, "Highest expected USD").input("125")
    run("Preview before locking")
    title = "Forecast amounts compatible across investigations"
    assert not _table(app, title)
    add(second, third, 1)
    run("Save my expectation")
    assert len(forecasts.expectations(tmp_path)[0]) == 1 and any("Preview" in w.value for w in app.warning)
    run("Preview before locking")
    assert _table(app, title) == [
        ["Predictions alone", "100 to 110 or 125 to 135", "Fits", "100 to 110 or Only 125"],
        ["With locked amounts", "125 to 135", "Outside", "Only 125"]]
    assert _table(app, "Other locked points held fixed")[0][0] == third[0]
    rows = _table(app, "One possible quarter across holdings")
    assert len(rows) == 3 and rows[2][1] == "125" and rows[2][-1] == "Quiet"
    assert [r[-1] for r in rows[:2]] == ["Uncovered", "Uncovered"]
    assert [r[-1] for r in _table(app, "How the same results fit each investigation")] == ["Alternative only"]*2
    assert len(forecasts.expectations(tmp_path)[0]) == 1
    run("Save my expectation")
    assert [r.usd for r in forecasts.expectations(tmp_path)[0]] == ["130", "106"]
