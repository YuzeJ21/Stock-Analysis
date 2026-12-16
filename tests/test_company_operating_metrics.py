from dataclasses import replace

import pytest

from src.company_operating_metrics import _metrics, _trailing_periods, operating_metrics_html
from src.verified_workbench_evidence import _verified_periods
from test_verified_workbench_evidence import _annual_and_quarterly_context, NOW


def test_operating_change_uses_exact_periods_and_links_cash_components():
    view = _annual_and_quarterly_context()
    html = operating_metrics_html(view, as_of=NOW)
    assert '2025-01-01 to 2025-12-31 · USD' in html
    assert '<td>150</td><td>120</td><td>+25.00%</td>' in html
    assert '<td>13.33%</td><td>-4.17%</td><td>+17.50 pp</td>' in html
    assert '<td>23</td><td>4</td><td>+475.00%</td>' in html
    assert 'Cash from operations − PP&amp;E' in html
    assert 'annual.htm' in html and 'quarter.htm' in html
    assert 'Cash after PP&E' not in html.split('Direct quarter')[1]
    assert 'four consecutive direct quarters' in html


@pytest.mark.parametrize('reason', ['currency', 'concept', 'date', 'receipt', 'coverage'])
def test_unsupported_or_mismatched_filing_period_never_has_a_computed_change(reason):
    view = _annual_and_quarterly_context()
    prior = next(p for p in view['business_trend']['periods'] if p['period_end'] == '2024-12-31')
    if reason == 'currency':
        prior['currency'] = 'CAD'
        for field in prior['fields'].values():
            field['unit'] = 'CAD'
    elif reason == 'concept':
        prior['fields']['revenue']['concept'] = 'RevenueFromContractWithCustomerExcludingAssessedTax'
    elif reason == 'date':
        prior['period_start'] = '2024-02-01'
        for field in prior['fields'].values():
            field['period_start'] = prior['period_start']
    elif reason == 'receipt':
        view['source_receipts'] = []
    else:
        prior['filing_status'] = 'pending'
    html = operating_metrics_html(view, as_of=NOW)
    assert '+25.00%' not in html and '+17.50 pp' not in html


def test_trailing_uses_direct_quarters_only_and_recomputes_margins():
    periods = _verified_periods(_annual_and_quarterly_context(), as_of=NOW, current_only=False)
    rows = [period for period in periods if period.kind == 'quarterly']
    rows.append(replace(rows[0], start='2024-10-01', end='2024-12-31'))
    result = _metrics(_trailing_periods(rows))
    assert result['revenue'].value == 480
    assert result['operating_income_ratio'].value == pytest.approx(48/480*100)
    assert 'cash_generation' not in result
    assert not _trailing_periods(rows[:3])
    assert not _trailing_periods(rows[:-1]+[replace(rows[-1], end='2024-12-30')])
    assert not _trailing_periods(rows[:-1]+[replace(rows[-1], currency='CAD')])
    changed = replace(rows[-1].facts['revenue'], definition=('us-gaap', 'SalesRevenueNet'))
    rows[-1] = replace(rows[-1], facts={**rows[-1].facts, 'revenue':changed})
    assert 'revenue' not in _metrics(_trailing_periods(rows))


def test_derived_cash_requires_total_cash_flow_and_positive_spending():
    periods = _verified_periods(_annual_and_quarterly_context(), as_of=NOW, current_only=False)
    period = periods[0]
    for key, value in [('capital_expenditures', -7), ('cash_from_operations', 4)]:
        fact = replace(period.facts[key], value=value)
        if key == 'cash_from_operations':
            fact = replace(fact, definition=('us-gaap', 'NetCashProvidedByUsedInOperatingActivitiesContinuingOperations'))
        row = replace(period, facts={**period.facts, key:fact})
        assert 'cash_generation' not in _metrics((row,))


def test_goods_only_sales_cannot_support_company_wide_operating_or_cash_margins():
    period = _verified_periods(_annual_and_quarterly_context(), as_of=NOW, current_only=False)[0]
    goods = replace(period.facts['revenue'], definition=('us-gaap', 'SalesRevenueGoodsNet'))
    metrics = _metrics((replace(period, facts={**period.facts, 'revenue': goods}),))
    assert 'operating_income_ratio' not in metrics
    assert 'cash_generation_ratio' not in metrics and 'capital_expenditures_ratio' not in metrics
    assert 'goods' in metrics['revenue'].label.lower()
    assert metrics['cash_generation'].value == 23
