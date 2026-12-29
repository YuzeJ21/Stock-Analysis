"""A conditional model revision needs new checked filings or a deliberate historical replay."""
from dataclasses import replace
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src.holdings_business_question import Answer, answer, parse
from src.holdings_dcf_progress import verified_dcf
from src.holdings_question_valuation import effect, signal
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_cash import _data, sales_pair as sales_pair, pair as pair


_TESTS = tuple(map(parse, ("Did operating margin rise QoQ?", "Did net income rise QoQ?")))


def test_missing_sales_alias_cannot_override_a_checked_counterexample_in_a_conditional_valuation(sales_pair):
    from src.holdings_question_overlap import score

    company, saves, context = _data(sales_pair)
    case, issue = verified_dcf(company.key, saves, context, {}, "version")
    assert not issue
    case = replace(case, saved="2026-09-30T00:00:00Z")
    tests = tuple(map(parse, ("Did revenue fall QoQ?", "Did net sales fall QoQ?")))
    answers = tuple(answer(company, t, case.inventory, set()) for t in tests)
    assert [a.status for a in answers] == ["Counterexample", "Unknown"]
    result = effect(case, tests, answers, 1, 0, 20., Decimal(10), include_known=False)
    assert result.upper == result.lower == score(tests, answers).ceiling == 0
    assert result.status == "Below threshold"


def test_new_filing_excludes_ties_and_conditional_and_financing_shocks_do_not_add(sales_pair):
    company, saves, context = _data(sales_pair)
    case, issue = verified_dcf(company.key, saves, context, {}, "version")
    assert not issue
    answers = tuple(answer(company, t, case.inventory, set()) for t in _TESTS)
    assert signal(_TESTS, answers, 2) == (True, "A + B")
    stamp = case.inventory["latest"]["quarterly"]["accepted_at"]
    tied = replace(case, saved=stamp)
    same = effect(tied, _TESTS, answers, 2, 0, 20., Decimal(20), include_known=False)
    assert same.lower == same.upper == 0 and same.timing == "Public by save"
    early = replace(case, saved="2026-09-30T00:00:00Z")
    result = effect(early, _TESTS, answers, 2, 100, 20., Decimal(20), include_known=False)
    assert result.lower == result.upper == 20 + Decimal("0.8") * result.financing
    assert result.timing == "After save" and result.status == "Additional from sales"
    unknown = Answer(company.key, (), (), "Missing")
    gap = answers[0], unknown
    uncertain = effect(early, _TESTS, gap, 2, 0, 20., Decimal(20), include_known=False)
    assert uncertain.lower == 0 and uncertain.upper == 20 and uncertain.status == "Depends on missing evidence"
    rates = effect(early, _TESTS, gap, 2, 100, 20., Decimal(1), include_known=False)
    assert rates.status == "WACC alone"
    repeated = _TESTS[0], parse("Did operating margin rise YoY?")
    assert signal(repeated, gap, 2)[0] is False


def _screen():
    import streamlit as st
    from src.holdings_question_overlap import render
    from src.holdings_profile import Position, PositionProfile
    from src.holdings_question_monitor import snapshot
    from src.holdings_question_history import Follow
    from src.holdings_business_question import answer, parse

    company, saves, context = st.session_state.data
    key = company.key
    profile = PositionProfile((Position(*key, 1),), "2026-10-29", True, (), "v1")
    questions = {}
    for text in ("Did operating margin rise QoQ?", "Did net income rise QoQ?"):
        result = answer(company, parse(text), context["inventories"][key], context["incomplete"])
        questions[text] = Follow(text, snapshot({key: result}), context["now"].isoformat())
    render(st, {key: company}, profile, context, questions, "1", history={key: saves})


def test_followed_question_valuation_requires_explicit_historical_replay_and_current_inventory(sales_pair):
    app = AppTest.from_function(_screen, default_timeout=15)
    data = _data(sales_pair)
    app.session_state.data = data
    app.run()
    _widget(app.multiselect, "Followed questions to compare").set_value(
        ["Did operating margin rise QoQ?", "Did net income rise QoQ?"]).run()
    _widget(app.checkbox, "Test a sales cut where business patterns overlap").check().run()
    title = "Valuation sensitivity to followed questions"
    assert not _table(app, title)
    _widget(app.number_input, "Conditional sales cut (%)").set_value(15.)
    _widget(app.number_input, "EV decline to investigate (%)").set_value(15.).run()
    assert _table(app, title)[0][1:] == ["A + B", "Public by save", "0.00%", "0.00%", "Below threshold"]
    _widget(app.checkbox, "Also apply the sales cut to results public by the model save").check().run()
    assert _table(app, title)[0][-2:] == ["15.00%", "Additional from sales"]
    assert not _table(app, "Exposure under conditional sales stress")
    data[2]["incomplete"].add(data[0].key)
    app.run()
    assert not _table(app, title) and _table(app, "Overlapping business questions")
