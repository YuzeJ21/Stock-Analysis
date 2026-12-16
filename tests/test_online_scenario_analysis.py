"""Online scenario calculations use the qualified annual issuer, never a market proxy."""
from copy import deepcopy
import json

import pytest

from src.online_research_tools import run_online_scenario
from test_online_research_tools import context, parameters


@pytest.mark.parametrize("growth,margin", [(.08, .15), (.10, .2), (.4, .45), (-.5, -.5), (0., 0.)])
def test_each_operating_cell_replays_the_same_forward_model(growth, margin):
    source = context()
    before = deepcopy(source)
    p = dict(parameters(), revenue_growth=growth, fcf_margin=margin)
    result = run_online_scenario(source, p)
    analysis = result['sensitivity']['operating']
    assert growth in analysis['growth'] and margin in analysis['margin']
    assert len(set(analysis['growth'])) == len(analysis['growth']) >= 2
    assert len(set(analysis['margin'])) == len(analysis['margin']) >= 2
    for i, g in enumerate(analysis['growth']):
        for j, m in enumerate(analysis['margin']):
            expected = run_online_scenario(source, dict(p, revenue_growth=g, fcf_margin=m))
            assert expected['status'] == 'calculated'
            assert analysis['enterprise_value_grid'][i][j] == expected['enterprise_value']
            assert analysis['growth_paths'][i] == expected['assumptions']['growth_path']
    assert source == before
    assert result['market_price_comparison'] is None
    assert result['saved_readiness_promoted'] is False
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("growth,margin,years", [(.08, .15, 5), (.23, .4, 10), (-.5, .45, 1)])
def test_reverse_dcf_round_trips_normalized_growth_without_assuming_share_data(growth, margin, years):
    source = context()
    p = dict(parameters(), revenue_growth=growth, forecast_years=years)
    reference = run_online_scenario(source, dict(p, fcf_margin=margin))
    baseline = run_online_scenario(source, dict(p, fcf_margin=0.))
    result = run_online_scenario(source, dict(p, fcf_margin=0.),
                                 assumed_enterprise_value=reference['enterprise_value'])
    assert result['reverse_dcf']['status'] == 'calculated'
    assert result['reverse_dcf']['required_fcff_margin'] == pytest.approx(margin)
    assert result['reverse_dcf']['checked_enterprise_value'] == pytest.approx(reference['enterprise_value'])
    assert result['assumptions']['assumed_enterprise_value'] == reference['enterprise_value']
    assert result['enterprise_value'] == baseline['enterprise_value'] == 0.
    assert result['input_identity'] != baseline['input_identity']
    assert result['value_per_assumed_share'] is result['market_price_comparison'] is None
    assert result['equity_value'] is None


def test_reverse_dcf_withholds_unattainable_margins_and_excluded_issuers():
    source = context()
    top = run_online_scenario(source, dict(parameters(), fcf_margin=.45))['enterprise_value']
    over = run_online_scenario(source, parameters(), assumed_enterprise_value=top*1.01)
    assert over['status'] == 'calculated'
    assert over['reverse_dcf']['status'] == 'withheld'
    assert over['reverse_dcf']['required_fcff_margin'] is None
    source['scenario_base'].update(status='excluded', reason='financial_sector_operating_company_dcf_excluded')
    skipped = run_online_scenario(source, parameters(), assumed_enterprise_value=top)
    assert skipped['status'] == 'excluded' and not skipped.get('reverse_dcf') and not skipped['sensitivity']


@pytest.mark.parametrize("value", [True, .0, -1., float('nan'), float('inf'), 10**25, '500'])
def test_reverse_dcf_needs_explicit_positive_finite_enterprise_value(value):
    result = run_online_scenario(context(), parameters(), assumed_enterprise_value=value)
    assert result['status'] == 'invalid' and not result.get('reverse_dcf')
    json.dumps(result, allow_nan=False)


def test_invalid_rates_and_missing_evidence_never_produce_reverse_results():
    bad_rates = run_online_scenario(context(), dict(parameters(), wacc=.05, terminal_growth=.05),
                                    assumed_enterprise_value=50)
    assert bad_rates['status'] == 'invalid' and not bad_rates.get('reverse_dcf')
    source = context()
    source['scenario_base']['source_refs'] = []
    missing = run_online_scenario(source, parameters(), assumed_enterprise_value=50)
    assert missing['status'] == 'withheld' and missing['sensitivity'] is None
    assert not missing.get('reverse_dcf')


@pytest.mark.parametrize("key,replacement", [
    ("ticker", "OTHER"), ("sec_cik", "0000004321"), ("source_revision", None),
    ("filing_inventory", {}), ("business_trend", {"periods": []}), ("scenario_base", None),
])
def test_detached_or_mismatched_filing_is_withheld(key, replacement):
    source = context()
    source[key] = replacement
    result = run_online_scenario(source, parameters(), assumed_enterprise_value=100)
    assert result['status'] == 'withheld'
    assert not result.get('reverse_dcf') and not result['sensitivity']
