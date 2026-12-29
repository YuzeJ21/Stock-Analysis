"""The synthetic latest 10-Q has cumulative cash only. No individual quarter can inherit it."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json

from src import holdings_passage_review as local
from src.holdings_business_review import _company
from src.holdings_fundamentals import QuarterSources
from src.holdings_interim_cash import review as compare
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import KEY, FICT, _context
from test_holdings_post_earnings import _after_close, review as review
from test_holdings_review_ui import _NOW, _open
from test_holdings_shared_theses import _shared
from test_holdings_watchlist_fit import _research

pytest_plugins = ("test_holdings_review_ui",)


def _cumulative(facts, filings):
    earlier = facts["Revenues"]["units"]["USD"][-1]
    for tag, value in (("Revenues", 310), ("NetCashProvidedByUsedInOperatingActivities", 70),
                       ("PaymentsToAcquirePropertyPlantAndEquipment", 10)):
        facts[tag]["units"]["USD"].append(dict(earlier, start="2024-01-01", val=value))


def _sample(amount=75):
    def set_amount(facts, filings):
        _after_close(facts, filings)
        _cumulative(facts, filings)
        facts["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"][2]["val"] = amount

    source, inv = _research(KEY, _context(set_amount), _NOW.isoformat())
    check = dict(filing_status="checked", filing_success_at=_NOW.isoformat())
    company = _company(FICT, source, inv, check, "Checked", (), (), _NOW)
    return company, source, inv


def test_disputed_cumulative_values_are_held_and_direct_quarter_never_supplies_a_missing_component():
    company, source, inv = _sample()
    new, old = compare(company, source, inv, _NOW)
    assert new.remaining == 55 and old.remaining == 60
    assert new.period.kind == "cumulative" and new.period.start == "2025-01-01"
    assert not new.above(27) and new.above(26)
    assert not replace(new, operations=Decimal("80")).above(25)
    assert "cash_from_operations" not in company.latest.period.facts
    other = _sample(35)[1]
    assert compare(company, QuarterSources(source, (other,)), inv, _NOW) == (None, None)
    damaged = deepcopy(source)
    damaged["context"]["observed_at"] = "2030-01-01T00:00:00Z"
    assert compare(company, QuarterSources(damaged, (source,)), inv, _NOW) == (None, None)
    negative = _sample(-20)
    row = compare(*negative, _NOW)[0]
    assert row.share is None and row.remaining == -40 and not row.above(0)


def test_portfolio_splits_unknowns_and_traces_cash_growth_consumed_by_investment(
        tmp_path, portfolio, review, monkeypatch):
    other, _, _ = _shared(tmp_path, portfolio, review, change=_cumulative)
    # The other fictional issuer has a quarter but no retained cumulative pair.
    def no_cash(facts, filings):
        _after_close(facts, filings)
        facts["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"].pop(2)

    review[0][KEY], review[1][KEY] = _research(KEY, _context(no_cash), portfolio[1][KEY]["filing_success_at"])
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda data: calls.append(json.loads(data)) or "A mix")
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "How much operating cash went to investment?").check().run()
    title = "Cumulative investment by holding"
    assert _table(app, title)[1] == ["MOCK", "2025-01-01", "2025-09-30", "$75.00", "$20.00", "$55.00", "26.67%"]
    assert _table(app, "Changes in cumulative cash after PP&amp;E") == [
        ["MOCK", "2024-09-30", "2025-09-30", "+$5.00", "−$10.00", "−$5.00", "Spending outweighed cash growth"]]
    assert len([b for b in app.get("link_button") if "MOCK · Cumulative 10-Q" in b.proto.label]) == 2
    _widget(app.number_input, "Review PP&E above this share of operating cash (%)").set_value(25).run()
    weights = "Stock exposure to cumulative spending"
    assert _table(app, weights)[0] == ["Above limit", "MOCK", "18.58%"]
    assert _table(app, weights)[3] == ["Unknown", "FICT, SAMP, TEST", "81.42%"]
    _widget(app.multiselect, "Cumulative results to question on this Mac").select("MOCK").run()
    _widget(app.text_input, "My explanation for these cash changes").input("Expansion rose.").run()
    _widget(app.text_input, "Competing explanation").input("Maintenance increased.").run()
    assert not calls
    _widget(app.button, "Ask this Mac about cash after investment").click().run()
    assert not app.exception and len(calls) == 1
    assert "2024-01-01" in str(calls) and "$55.00" in str(calls)
    assert all(s not in str(calls) for s in ("MOCK", "Revisit", "https://", "18.58%"))
    portfolio[1][KEY]["price_status"] = "stale"
    app.run()
    assert all(r[2] == "—" for r in _table(app, weights))
    portfolio[1][other]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, title)[1][-1] == "Unknown"
    assert not _table(app, weights) and not any("Question about MOCK" in x.value for x in app.text)
