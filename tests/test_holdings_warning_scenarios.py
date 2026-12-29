"""Synthetic overlapping tests with direction conflicts and a strict review rule."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_warning_scenarios import choices, extreme
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_open_forecasts import _open_quarter
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio


def test_exact_boundaries_and_mixed_filed_and_pending_results_preserve_one_witness_per_company():
    lock = replace(ENTRY, usd="0", low_usd="-1", high_usd="1", review_when="Above", review_usd="0")
    both = ((1, Decimal("-0.01"), True), (2, Decimal(0), False))
    # Only the open interval between the comparables satisfies both. The third test already has a filed result.
    groups = {"A": choices(lock, both, 4), "B": choices(None, (), 1),
              "C": choices(None, (), 2), "D": choices(None, (), 4)}
    biggest = extreme(groups, {}, largest=True, quiet=True)
    assert biggest.members == ("A", "B", "C", "D") and biggest.choices["A"].amount == Decimal("-0.005")
    assert biggest.choices["A"].triggered is False and biggest.shared == 7
    weights = dict(A=5, B=10, C=40, D=3, E=42)
    smallest = extreme(groups, weights, largest=False, quiet=True)
    assert smallest.size == 18 and smallest.choices["A"].amount == 0
    groups["A"] = choices(replace(lock, review_usd="-2"), both, 4)
    assert extreme(groups, weights, largest=False, quiet=True) is None
    assert extreme(groups, weights, largest=True, quiet=False).size == 58


def _overlap(tmp_path, portfolio, monkeypatch):
    profile, first, ids = _open_quarter(tmp_path, portfolio, monkeypatch)
    clock = _NOW-timedelta(days=1)
    monkeypatch.setattr(journal, "_now", lambda: clock)
    period = "2027-01-01", "2027-03-31"
    refs = []
    for event, direction, key in (("Stronger demand", "rises", ids[1]), ("Lost orders", "falls", ids[2])):
        links = (journal.Link(*first, "Demand", f"Revenue {direction} YoY.", *period),
                 journal.Link(*key, "Supplier", "Revenue rises YoY.", *period))
        version = journal.load_tests(tmp_path, profile, clock)[2]
        saved = journal.save_plan(tmp_path, profile.revision, version, event, "Check orders", links, "2027-06-01")
        refs.append(journal.reference(saved))
        clock += timedelta(minutes=1)
    clock = _NOW
    for key in ids[:3]:
        inputs = dict(low_usd="80", high_usd="120", review_when="Above", review_usd="100") if key == first else {}
        forecasts._save(tmp_path, ids, forecasts.expectations(tmp_path)[1], key, *period, "Revenues",
                        "100" if key == first else "110", **inputs)
    app = _open(tmp_path)
    _section(app, "Business review")
    for label in ("Test one event across holdings", "When did more than one holding trigger the same business test?"):
        _widget(app.checkbox, label).check().run()
    _widget(app.multiselect, "Business tests to trace in filing order").set_value(refs).run()
    return app, ids


def test_business_review_rules_out_contradictory_warnings_and_drops_results_on_stale_evidence(
        tmp_path, portfolio, monkeypatch):
    app, ids = _overlap(tmp_path, portfolio, monkeypatch)
    before = forecasts.expectations(tmp_path)
    title = "Jointly possible shared warnings"
    assert not _table(app, title)
    label = "Which shared warnings could my dollar rules miss?"
    _widget(app.checkbox, label).check().run()
    rows = _table(app, title)
    assert [row[1] for row in rows] == ["0.00%", "0.00%"]
    assert rows[1][3] == f"{ids[0][0]}, {ids[2][0]}" and rows[1][2] != "100.00%"
    example = _table(app, "Pending amounts in this example")
    assert [r[-2:] for r in example] == [["$80.00", "Quiet"], ["$110.00", "No rule"]]*2
    _widget(app.selectbox, "Inspect a consistent outcome").select_index(3).run()
    assert _table(app, "Pending amounts in this example")[0][-2:] == ["$100.00", "Quiet"]
    portfolio[1][ids[3]]["price_status"] = "stale"
    app.run()
    _widget(app.checkbox, label).check().run()
    assert _table(app, title)[0][2] == "2 holdings"
    portfolio[1][ids[2]]["filing_comparison_incomplete"] = True
    app.run()
    _widget(app.checkbox, label).check().run()
    assert not _table(app, title) and _table(app, "Unresolved forecast comparisons")[0][0] == ids[2][0]
    assert forecasts.expectations(tmp_path) == before
