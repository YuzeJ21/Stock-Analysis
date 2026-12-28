"""Optional local review prompts are anchored to one issuer, KPI and reporting period."""
from copy import deepcopy
from dataclasses import replace

import pytest

from src import holdings_kpi_review as watch
from src.online_research_context_store import _snapshot
from test_holdings_fundamentals import FICT, KEY, NOW, _amended, _context
from test_holdings_kpi_review import _held, _open, _path


def _read(measure, operator, amount, inventory=None, issuer=FICT):
    return watch.threshold_reading(issuer, measure, (operator, amount), _snapshot(_context()), inventory, NOW.date())


def test_review_basis_follows_reported_inputs_and_rule_independently_of_fresh_check_time():
    from datetime import timedelta
    from test_holdings_review_ui import _NOW
    from test_holdings_watchlist_fit import _research

    context = _context()
    annual = {p["period_end"]: p["fields"] for p in context["business_trend"]["periods"] if p["kind"] == "annual"}

    def evaluate(level="14", now=_NOW):
        snapshot, inventory = _research(KEY, context, now.isoformat())
        check = {"filing_status": "checked", "filing_success_at": now.isoformat()}
        return watch.review_threshold(FICT, "operating_income_ratio", ("Year below", level), snapshot,
                                      inventory, check, "Checked", now, (1, 2, 3, 4))[2]

    original = evaluate()
    later = evaluate(now=_NOW + timedelta(hours=1))
    assert later.inventory_digest != original.inventory_digest and later.basis_digest == original.basis_digest
    assert evaluate(level="15").basis_digest != original.basis_digest
    assert evaluate(level="13") is None
    annual["2025-12-31"]["cash_from_operations"]["value"] += 1
    assert evaluate().basis_digest == original.basis_digest
    annual["2024-12-31"]["operating_income"]["value"] -= 1
    assert evaluate().basis_digest != original.basis_digest
    annual["2024-12-31"]["operating_income"]["value"] += 1
    # Same ratio, different inputs. The previous interpretation may no longer apply.
    for key in ("operating_income", "revenue"):
        annual["2025-12-31"][key]["value"] *= 2
    changed = evaluate()
    assert changed.detail == original.detail and changed.basis_digest != original.basis_digest


def test_draft_kpi_needs_a_held_issuer_and_original_period_before_the_forecast(monkeypatch):
    from datetime import date, timedelta
    from types import SimpleNamespace
    from test_holdings_intelligence import THESIS
    from test_holdings_review_ui import _NOW
    from test_holdings_watchlist_fit import _research

    snapshot, inventory = _research(KEY, _context(), _NOW.isoformat())
    profile = SimpleNamespace(confirmed=True, unmatched=False, positions=[SimpleNamespace(identity=KEY)], revision=(1,))
    check = {"filing_status": "checked", "filing_success_at": _NOW.isoformat()}
    monkeypatch.setattr(watch, "preferences", lambda *_: (
        {KEY: "revenue"}, {KEY: ("Quarter above", "150")}, (1, 2, 3, 4)))
    shown = []
    st = SimpleNamespace(checkbox=lambda *a, **kw: shown.append(a[0]) or False)

    def render(start=date(2027, 1, 1), now=_NOW):
        shown.clear()
        watch.render_draft_kpi(st, None, profile, FICT, snapshot, inventory, check, "Checked", now,
                               start, date(2027, 3, 31), "Revenue", THESIS)
        return bool(shown)

    assert render()
    assert not render(date.fromisoformat(inventory["latest"]["quarterly"]["period_end"]))
    assert not render(now=_NOW + timedelta(days=2))
    check["filing_comparison_incomplete"] = True
    assert not render()
    check.pop("filing_comparison_incomplete")
    profile.positions.clear()
    assert not render()


def test_retained_annual_disputes_withhold_only_the_conflicting_kpi_and_its_dependents():
    from src.holdings_fundamentals import financial_periods
    from test_holdings_earnings_review import _retained

    context = _context()
    latest = _snapshot(context)
    packet = context["filing_inventory"]
    other = deepcopy(context)
    trend = other["business_trend"]
    annual = {p["period_end"]: p["fields"] for p in trend["periods"] if p["kind"] == "annual"}
    annual["2025-12-31"]["operating_income"]["value"] = 50
    annual["2024-12-31"]["revenue"]["value"] = 900

    def threshold(saves, metric, rule=("Year below", "14")):
        return watch.threshold_evidence(FICT, metric, rule, saves, packet, NOW.date())

    assert threshold(_retained(latest, other, "2028-01-01T12:00:00Z"), "operating_income_ratio")[0][0] is True
    source = _retained(latest, other)
    missing, prior = threshold(source, "operating_income_ratio")
    assert missing[0] is None and prior is None and "Saved copies disagree on Operating income" in missing[1]
    assert threshold(source, "operating_income")[0][0] is None
    assert threshold(source, "operating_income", ("Quarter above", "0"))[0][0] is True
    reading, earlier = threshold(source, "revenue", ("Year above", "100"))
    assert reading[0] is True and earlier is None
    annual_row = next(r for r in financial_periods(FICT, source, today=NOW.date(), inventory=packet)
                      if r.kind == "annual")
    assert annual_row.revenue == 150 and annual_row.net_income == 24
    assert annual_row.operating_margin_pct is None and annual_row.revenue_yoy_pct is None
    assert annual_row.cash_bridge is None
    cells = watch._cells(FICT, "operating_income_ratio", source, packet, NOW.date())
    assert "13.33%" not in cells and "Saved copies disagree on Operating income" in cells
    # A disagreement within one save fails that field's independent annual validation.
    other["earnings_components"]["fields"]["diluted_eps"]["value"] = 22
    assert threshold(_retained(latest, other), "diluted_eps")[0][0] is True
    trend["reported_earnings"]["annual:2025-12-31"]["fields"]["diluted_eps"]["value"] = 22
    source = _retained(latest, other)
    assert threshold(source, "diluted_eps")[0][0] is None
    assert threshold(source, "net_income", ("Year above", "20"))[0][0] is True
    assert threshold(latest, "operating_income_ratio")[0][0] is True


def test_above_below_equality_zero_and_negative_thresholds_use_the_selected_period():
    hit, text, link = _read("revenue", "Quarter above", "120")
    assert hit and "130" in text and "120" in text and "2025-09-30" in text
    assert link.startswith("https://www.sec.gov/Archives/edgar/data/1234/")
    assert _read("revenue", "Quarter below", "130")[0] is False
    assert _read("revenue", "Year above", "130")[0] is True
    assert _read("operating_income_ratio", "Year below", "14")[0] is True
    assert _read("operating_income", "Year above", "-5")[0] is True
    assert _read("diluted_eps", "Quarter above", "0")[0] is True


def test_prompt_distance_uses_the_same_precision_as_the_rule_and_never_infers_good_or_bad():
    hit, text, _ = _read("operating_income_ratio", "Year below", "14")
    assert hit and "0.666667 percentage points below threshold" in text
    assert "Gap narrowed from 18.166667 percentage points" in text
    assert "Gap widened from 10 USD" in _read("revenue", "Quarter above", "110")[1]
    assert "Gap" not in _read("revenue", "Quarter above", "120")[1]
    assert "0.01 USD per share above threshold" in _read("diluted_eps", "Year above", "0.65")[1]
    hit, text, _ = _read("operating_income_ratio", "Year below", "13.333333")
    assert not hit and "At threshold" in text and "Gap" not in text


def test_nearing_or_moving_away_from_a_threshold_without_triggering_it():
    for operator, amount, phrase in (("Quarter above", "140", "Gap narrowed from 20 USD"),
                                     ("Quarter below", "110", "Gap widened from 10 USD")):
        hit, text, _ = _read("revenue", operator, amount)
        assert hit is False and "Neither period met" in text and phrase in text
    for operator, amount in (("Quarter above", "130"), ("Quarter below", "120"), ("Quarter above", "125")):
        assert "Gap" not in _read("revenue", operator, amount)[1]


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
