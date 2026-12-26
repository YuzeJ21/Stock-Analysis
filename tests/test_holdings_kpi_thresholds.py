"""Optional local review prompts are anchored to one issuer, KPI and reporting period."""
from dataclasses import replace

import pytest

from src import holdings_kpi_review as watch
from src.online_research_context_store import _snapshot
from test_holdings_fundamentals import FICT, KEY, NOW, _amended, _context
from test_holdings_kpi_review import _held, _open, _path


def _read(measure, operator, amount, inventory=None, issuer=FICT):
    return watch.threshold_reading(issuer, measure, (operator, amount), _snapshot(_context()), inventory, NOW.date())


def test_above_below_equality_zero_and_negative_thresholds_use_the_selected_period():
    hit, text, link = _read("revenue", "Quarter above", "120")
    assert hit and "130" in text and "120" in text and "2025-09-30" in text
    assert link.startswith("https://www.sec.gov/Archives/edgar/data/1234/")
    assert _read("revenue", "Quarter below", "130")[0] is False
    assert _read("revenue", "Year above", "130")[0] is True
    assert _read("operating_income_ratio", "Year below", "14")[0] is True
    assert _read("operating_income", "Year above", "-5")[0] is True
    assert _read("diluted_eps", "Quarter above", "0")[0] is True


def test_missing_quarter_or_superseded_annual_never_replaces_a_requested_period():
    assert _read("cash_generation", "Quarter above", "0")[0] is None
    new = _context(_amended)["filing_inventory"]
    assert _read("revenue", "Year above", "1", new)[0] is None
    assert _read("revenue", "Quarter above", "1", new)[0] is True
    assert _read("revenue", "Quarter above", "1", issuer=replace(FICT, sec_cik="0000004567"))[0] is None


@pytest.mark.parametrize(("condition", "level", "hit", "status"), [
    ("Quarter above", "120", True, "Only the latest period met"),
    ("Quarter above", "110", True, "Both periods met"),
    ("Quarter below", "130", False, "Only the prior period met"),
    ("Quarter below", "120", False, "Neither period met"),
    ("Year above", "130", True, "Only the latest period met"),
])
def test_current_threshold_is_applied_to_adjacent_operating_periods(condition, level, hit, status):
    reading, prior = watch.threshold_evidence(FICT, "revenue", (condition, level), _snapshot(_context()),
                                               None, NOW.date())
    end = "2024-12-31" if condition.startswith("Year") else "2025-06-30"
    assert reading[0] is hit and status in reading[1] and f"{end} · 120" in reading[1]
    assert prior[0] == end and prior[1].startswith("https://www.sec.gov/Archives/")


@pytest.mark.parametrize("damage", ["amendment", "gap", "definition", "eps", "missing"])
def test_prior_evidence_gaps_do_not_override_an_independent_current_kpi(damage):
    from test_online_filing_context import _filing

    context = _context()
    inventory = context["filing_inventory"]
    rows = context["business_trend"]["periods"]
    prior = next(row for row in rows if row["period_end"] == "2025-06-30")
    if damage == "amendment":
        def amend(facts, filings):
            filings.append(_filing("2025-06-30", "2026-05-12", "0000001234-26-000058", "10-Q/A"))
        inventory = _context(amend)["filing_inventory"]
    elif damage == "gap":
        rows.remove(prior)
    elif damage == "definition":
        prior["fields"]["revenue"]["concept"] = "RevenueFromContractWithCustomerExcludingAssessedTax"
    elif damage == "missing":
        prior["fields"].pop("revenue")
    measure = "diluted_eps" if damage == "eps" else "revenue"
    reading, comparison = watch.threshold_evidence(FICT, measure, ("Quarter above", "0"), _snapshot(context),
                                                   inventory, NOW.date())
    assert reading[0] is True and "2025-09-30" in reading[1]
    assert comparison is None and "2025-06-30" not in reading[1]


@pytest.mark.parametrize("rule", [("Year below", ""), ("Year below", "NaN"), ("Quarter above", "1e6"),
                                  ("Year below", "1,000"), ("Unknown", "0"), ("Quarter below", "1%")])
def test_invalid_threshold_keeps_legacy_file_unchanged(tmp_path, rule):
    issuers = _held(tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in issuers)
    watch._save(tmp_path, ids, {KEY: "revenue"}, None)
    previous = _path(tmp_path).read_bytes()
    choices, rules, rev = watch.preferences(tmp_path)
    assert not rules
    with pytest.raises(ValueError):
        watch._save(tmp_path, ids, choices, rev, rules={KEY: rule})
    assert _path(tmp_path).read_bytes() == previous


def test_threshold_is_opt_in_survives_reopen_and_clears_on_measure_change(tmp_path):
    issuers = _held(tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in issuers)
    watch._save(tmp_path, ids, {KEY: "revenue"}, None)
    old = watch.preferences(tmp_path)[-1]
    app = _open(tmp_path, issuers)
    next(x for x in app.selectbox if x.label == "FICT review when").select("Quarter above")
    next(x for x in app.text_input if x.label.startswith("FICT threshold")).input("100")
    next(x for x in app.button if x.label == "Save review thresholds").click().run()
    assert not app.exception
    choices, rules, _ = watch.preferences(tmp_path)
    assert rules == {KEY: ("Quarter above", "100")} and choices == {KEY: "revenue"}
    with pytest.raises(ValueError):
        watch._save(tmp_path, ids, choices, old)
    reopened = _open(tmp_path, issuers)
    assert any(x.value == "100" for x in reopened.text_input)
    next(x for x in reopened.selectbox if x.label == "FICT metric").select("Net income")
    next(x for x in reopened.button if x.label == "Save KPI choices").click().run()
    assert not reopened.exception and watch.preferences(tmp_path)[:2] == ({KEY: "net_income"}, {})


def test_no_op_threshold_save_does_not_discard_a_former_holdings_watch(tmp_path):
    from test_holdings_profile import _position, _save

    issuers = _held(tmp_path)
    ids = tuple((i.ticker, i.sec_cik) for i in issuers)
    watch._save(tmp_path, ids, {KEY: "revenue", ids[1]: "net_income"}, None,
                rules={ids[1]: ("Quarter above", "20")})
    previous = watch.preferences(tmp_path)
    _save(tmp_path, issuers, (_position(issuers[0]),))
    app = _open(tmp_path, issuers[:1])
    assert any("former holdings" in c.value for c in app.caption)
    next(b for b in app.button if b.label == "Save review thresholds").click().run()
    assert not app.exception and watch.preferences(tmp_path) == previous
