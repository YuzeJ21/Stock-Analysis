"""The annual totals can each suffice even when no common set of quarters does."""
from dataclasses import replace
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_guidance as guidance
from src.holdings_dcf_progress import progress
from src.holdings_sales_coverage import coverage
from src.holdings_sales_guidance import agreement, quarters
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_progress import _sample, _open
from test_holdings_sales_coverage import _drafts
from test_holdings_sales_progress import pair as pair, sales_pair as sales_pair


def _guides(first, last):
    return (
        guidance.Guidance(first.ticker, first.sec_cik, first.start, first.end, first.basis, "2026-07-01", "30", "40",
                          False, "First guidance.", "https://example.org/first", "2026-07-02T15:00:00Z"),
        guidance.Guidance(last.ticker, last.sec_cik, last.start, last.end, last.basis, "2026-10-02", "31", "38",
                          False, "Second guidance.", "https://example.org/second", "2026-10-03T15:00:00Z"),
        guidance.Guidance(last.ticker, last.sec_cik, last.start, last.end, last.basis, "2026-10-21", "31", "35",
                          False, "New ceiling.", "https://example.org/change", "2026-10-22T15:00:00Z"))


def test_exact_timing_disjoint_ranges_and_late_entry_cannot_fill_a_joint_requirement(sales_pair):
    data = _sample(sales_pair, count=2)
    model, _ = progress(*data, {}, "v1")
    first, last = _drafts(data)
    now = data[2]["now"]
    case = coverage(model.year, (first, last), model.target, now)
    a, b, c = _guides(first, last)
    rows = tuple(quarters(case, (a, replace(b, saved_at=last.saved_at), c), now))
    assert not rows[1].before and agreement(rows, "At lock")[0] is None
    assert agreement(rows, "Latest", joint=True)[0] == (Decimal(61), Decimal(71))
    exact = replace(c, low="38", high="38")
    rows = tuple(quarters(case, (a, b, exact), now))
    assert agreement(rows, "Latest", joint=True)[0] == (68, 74)
    rows = tuple(quarters(case, (a, b, replace(c, low="39", high="39")), now))
    assert agreement(rows, "Latest", joint=True) == (None, "Disjoint · 2026-12-31")
    for invalid in (replace(a, basis="SalesRevenueNet"), replace(a, ticker="OTHER"),
                    replace(a, saved_at="2026-09-30T12:00:00Z")):
        rows = tuple(quarters(case, (invalid, b, c), now))
        assert not agreement(rows, "Latest")[0]


def test_separate_totals_mask_opposite_ceilings_and_a_withdrawal_removes_only_current_totals(
        sales_pair, tmp_path, monkeypatch):
    data = _sample(sales_pair, count=2)
    entries = _drafts(data)
    versions = _guides(*entries)
    monkeypatch.setattr(forecasts, "expectations", lambda root: (entries, None))
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: (versions, None))
    app = _open(data, tmp_path)
    _widget(app.checkbox, "Can all my remaining forecasts support this annual target?").check().run()
    _widget(app.checkbox, "Can the same sales path fit my ranges and management guidance?").check().run()
    title = "Can one remaining sales path meet the DCF?"
    rows = _table(app, title)
    assert [row[2] for row in rows] == ["$74.00", "$78.00", "$74.00", "$75.00", "$71.00"]
    assert rows[-1][-2:] == ["−$2.20", "Below target"]
    assert any("No single set of quarterly sales" in w.value for w in app.text)
    detail = "Which ceilings constrain a recovery?"
    assert [r[-2:] for r in _table(app, detail)] == [["$2.20", "$0.00"], ["$0.00", "$2.20"]]
    versions += (replace(versions[-1], low="", high="", withdrawn=True, published="2026-10-23",
                         saved_at="2026-10-24T12:00:00Z"),)
    app.run()
    assert _table(app, title)[:3] == rows[:3] and _table(app, title)[-1][-1] == "Incomplete · 2026-12-31"
    assert not _table(app, detail) and _table(app, "DCF using all remaining estimates")
