"""A later 10-K scores only the hypothetical sales paths available before fiscal close."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json

from src import holdings_passage_review as local
from src.holdings_annual_learning import assess
from src.holdings_dcf_outcomes import review
from src.online_research_tools import run_online_scenario
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_challenge import _open_with_journal
from test_holdings_dcf_outcomes import _case, _stamp
from test_holdings_sales_progress import _capture_dcf, pair as pair, sales_pair as sales_pair
from test_holdings_valuation import parameters


def _change(sales_pair, amount, stamp="2025-12-22T12:00:00+00:00"):
    context = deepcopy(sales_pair[1])
    scenario = run_online_scenario(context, parameters() | {"revenue_growth": amount, "fcf_margin": .2})
    context.update(scenario=scenario, assumptions=scenario["assumptions"])
    return _stamp(_capture_dcf(context), stamp)


def test_applied_growth_excludes_year_end_and_counts_each_year_once(sales_pair):
    args = _case(sales_pair)
    args[1].extend((_change(sales_pair, .2), _change(sales_pair, .3, "2025-12-31T00:00:00Z"),
                    _change(sales_pair, .1, "2025-11-01T00:00:00Z")))
    history = {}
    outcome, issue = review(*args, revisions=history)
    assert outcome and not issue
    rows = history[args[0].ticker]
    assert [r.amount for r in rows] == list(map(Decimal, ("130.56", "130.56", "140.16")))
    assert assess(rows, outcome.progress)[:3] == ("Closer", Decimal("9.60"), "Last")
    symmetric = replace(rows[-1], amount=Decimal("169.44"))
    assert assess((*rows[:1], symmetric), outcome.progress)[:3] == ("Tied", 0, "Half change")


def test_ambiguous_or_unreproducible_earlier_path_withholds_learning_without_losing_latest(sales_pair):
    args = _case(sales_pair)
    early = args[1][1]
    args[1].append(_change(sales_pair, .2))
    args[1].append(_change(sales_pair, .3, early["saved_at"]))
    history = {}
    assert review(*args, revisions=history)[0] and history[args[0].ticker] == ()
    args[1].pop()
    broken = deepcopy(early)
    broken["context"]["scenario"]["enterprise_value"] += 5
    args[1][1] = _stamp(broken, broken["saved_at"])
    assert review(*args, revisions=history)[0] and history[args[0].ticker] == ()


def test_opt_in_challenge_uses_the_selected_pre_save_reasoning_and_dated_results_only(
        tmp_path, sales_pair, monkeypatch):
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: calls.append(json.loads(packet)) or "A persistence")
    app, path, original = _open_with_journal(tmp_path, sales_pair)
    app.session_state.args[1].append(_change(sales_pair, .2))
    app.checkbox(key="hp-dcf-lasting").uncheck().run()
    app.checkbox(key="hp-dcf-revisions").check().run()
    assert _table(app, "Did later sales assumptions reduce the error?")[0][-3:] == ["Closer", "+8.00 pp", "Last"]
    _widget(app.checkbox, "Challenge the reasoning behind these sales estimates").check().run()
    _widget(app.checkbox, "Recall the thesis available at that save").check().run()
    assert not calls and _widget(app.text_input, "Reasoning to challenge").value == "Repeat orders are durable."
    _widget(app.button, "Ask this Mac about the annual result").click().run()
    packet, = calls
    assert all(x not in str(packet) for x in ("Later hindsight", "FICT", "WACC", "140.16", "130.56"))
    assert all(p["date"] == "2026-02-01" for p in packet["passages"])
    assert any("Question about annual sales" in t.value for t in app.text)
    _widget(app.selectbox, "Use reasoning from before this model").select_index(1).run()
    assert _widget(app.text_input, "Reasoning to challenge").value == ""
    assert not any("Question about annual sales" in t.value for t in app.text)
    _widget(app.checkbox, "Recall the thesis available at that save").check().run()
    assert _widget(app.text_input, "Reasoning to challenge").value == "Later hindsight."
    assert len(calls) == 1 and path.read_bytes() == original
