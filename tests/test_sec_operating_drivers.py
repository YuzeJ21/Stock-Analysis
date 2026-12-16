from datetime import timedelta
import json

import pytest
from streamlit.testing.v1 import AppTest

from src.sec_operating_drivers import inspect_drivers
from src.sec_operating_drivers_ui import drivers_html, _topics
from test_sec_online_quarter_evidence import _financial, _xml, CIK, OBSERVED, SOURCE


def _context(key, member, start='2026-04-01', end='2026-06-30', cik=CIK):
    segment = (f'<x:segment><dim:explicitMember dimension="g:ProductOrServiceAxis">co:{member}Member'
               f'</dim:explicitMember></x:segment>') if member else ''
    period = f'<x:startDate>{start}</x:startDate><x:endDate>{end}</x:endDate>' if start else f'<x:instant>{end}</x:instant>'
    return (f'<x:context id="{key}"><x:entity><x:identifier scheme="http://www.sec.gov/CIK">{cik}</x:identifier>'
            f'{segment}</x:entity><x:period>{period}</x:period></x:context>')


def _fact(name, key, amount, identifier, unit='money'):
    return (f'<ix:nonFraction name="{name}" contextRef="{key}" unitRef="{unit}" scale="3" decimals="-3" '
            f'id="{identifier}">{amount}</ix:nonFraction>')


def _filing(extra=''):
    contexts = (_context('svc', 'DigitalServices')
                + _context('prior', 'DigitalServices', '2025-04-01', '2025-06-30')
                + _context('alt', 'OtherServices', '2025-04-01', '2025-06-30')
                + _context('close', None, None) + _context('other', 'DigitalServices', cik='0000009999'))
    facts = (_fact('g:Revenues', 'svc', 80, 'conv')
             + _fact('g:OperatingIncomeLoss', 'svc', 20, 'income')
             + _fact('g:Revenues', 'prior', 74, 'prior-conv')
             + _fact('g:Revenues', 'alt', 75, 'wrong-dimension')
             + _fact('g:Revenues', 'other', 42, 'wrong-cik')
             + _fact('g:InventoryNet', 'close', 5, 'inv')
             + _fact('co:PlatformAssets', 'close', 42, 'assets'))
    return (_xml().replace('<html ', '<html xmlns:co="https://example.com/20260630" ')
            .replace('</head>', contexts+'</head>').replace('</body>', facts+extra+'</body>'))


def _drivers(xml=None, **overrides):
    options = dict(ticker='FICT', cik=CIK, kind='quarterly', as_of=OBSERVED, user_agent='Fixture',
                   fetcher=lambda url, agent: ((xml or _filing()).encode(), {}, url))
    return inspect_drivers(_financial(), **{**options, **overrides})


def test_exact_filing_discloses_segments_and_instant_balances_with_matched_comparatives():
    drivers = _drivers()
    assert drivers.source == SOURCE
    html = drivers_html(drivers)
    assert 'Digital Services · Revenue' in html and '80,000' in html and '74,000' in html
    assert 'prior-conv' in html and 'wrong-cik' not in html and 'wrong-dimension' not in html
    assert '25.00%' in html and 'Inventory, net' in html and 'Platform Assets (issuer tag)' in html
    assert '2026-01-01' not in html  # Cumulative cash flows have different dates.
    assert 'Inventory' not in drivers_html(drivers, filter_text='digital')
    assert 'No matching' in drivers_html(drivers, filter_text='missing')


@pytest.mark.parametrize('reason', ['changed_member', 'prior_malformed', 'changed_concept', 'unmatched_duration'])
def test_prior_comparison_requires_same_definition_unit_and_dates(reason):
    doc = _filing()
    if reason == 'changed_member':
        doc = doc.replace('co:DigitalServicesMember', 'co:RenamedMember', 1)
    elif reason == 'changed_concept':
        doc = doc.replace('g:Revenues" contextRef="prior"', 'g:SalesRevenueNet" contextRef="prior"')
    elif reason == 'unmatched_duration':
        doc = doc.replace('2025-04-01', '2025-01-01')
    else:
        doc = doc.replace('74</ix:nonFraction>', 'unknown</ix:nonFraction>')
    html = drivers_html(_drivers(doc))
    assert '80,000' in html and 'prior-conv' not in html


@pytest.mark.parametrize('extra', [
    _fact('g:Revenues', 'svc', 18, 'duplicate'),
    _fact('g:Revenues', 'svc', 80, 'duplicate', unit='unknown'),
    _fact('g:Revenues', 'svc', 'invalid', 'duplicate'),
])
def test_conflicts_withhold_only_affected_metric_and_derived_margin(extra):
    html = drivers_html(_drivers(_filing(extra)))
    assert 'Digital Services · Revenue' not in html and '25.00%' not in html
    assert 'Inventory, net' in html and 'Withheld 1' in html


def test_only_current_local_verified_issuer_can_request_a_document(monkeypatch):
    def no_network(*args):
        raise AssertionError('unexpected source call')
    assert _drivers(cik='0000009999', fetcher=no_network) is None
    assert _drivers(as_of=OBSERVED+timedelta(hours=25), fetcher=no_network) is None
    assert _drivers(user_agent=None, fetcher=no_network) is None
    assert _drivers(_filing().replace('>10-Q<', '>10-K<')) is None
    assert _drivers(fetcher=lambda *_: (_filing().encode(), {}, SOURCE+'-alternate')) is None
    monkeypatch.setattr('src.sec_operating_drivers._private_evidence_available', lambda: False)
    assert _drivers(fetcher=no_network) is None


def test_local_topics_cannot_cross_profile_or_issuer_or_follow_links(tmp_path):
    directory = tmp_path / 'data' / 'local'
    directory.mkdir(parents=True)
    path = directory / 'operating_metrics.json'
    path.write_text(json.dumps({CIK:['Product revenue']}))
    path.chmod(0o600)
    assert _topics(tmp_path, 'local', CIK) == ('Product revenue',)
    assert not _topics(tmp_path, 'default', CIK)
    assert not _topics(tmp_path, 'local', '0000005678')
    path.rename(directory / 'private')
    path.symlink_to(directory / 'private')
    assert not _topics(tmp_path, 'local', CIK)


def _app():
    from pathlib import Path
    import streamlit as st
    from src.sec_operating_drivers_ui import render_drivers
    from test_sec_online_quarter_evidence import OBSERVED, _financial, CIK

    render_drivers(st, dict(ticker='FICT', sec_cik=CIK, profile_key='local'), _financial(),
                   user_agent='Fixture', project_root=Path.cwd(), as_of=OBSERVED)


def test_explicit_check_rerender_and_source_outage(monkeypatch):
    calls = []
    def fetch(url, agent):
        calls.append(url)
        if len(calls) > 1:
            raise OSError('offline')
        return _filing().encode(), {}, url
    monkeypatch.setattr('src.sec_operating_drivers._fetch_html', fetch)
    app = AppTest.from_function(_app, default_timeout=25).run()
    assert not app.exception and calls == []
    app.button[0].click().run()
    assert not app.exception and calls == [SOURCE]
    assert 'Digital Services' in app.markdown[-1].value
    app.text_input[0].set_value('inventory').run()
    assert not app.exception and calls == [SOURCE] and 'Digital Services' not in app.markdown[-1].value
    app.button[0].click().run()
    assert not app.exception and calls == [SOURCE, SOURCE]
    assert app.warning and 'Inventory, net' in app.markdown[-1].value


def _automotive():
    rows = [
        ('Automotive regulatory credits', _fact('g:Revenues', 'credit', 8, 'credits')),
        ('Total automotive revenues', _fact('g:Revenues', 'auto', 108, 'total')),
        ('Total automotive cost of revenues', _fact('g:CostOfRevenue', 'auto', 75, 'cost')),
    ]
    return _filing(_context('auto', 'Automotive') + _context('credit', 'AutomotiveRegulatoryCredits')
                   + '<table><tbody>' + ''.join(f'<tr><td>{label}</td><td>{value}</td></tr>'
                                                 for label, value in rows) + '</tbody></table>')


def test_adjusted_margin_needs_declared_subtotals_and_matching_credit_member_in_one_statement():
    xml = _automotive()
    html = drivers_html(_drivers(xml), filter_text='gross margin')
    assert '30.56%' in html and '25.00%' in html
    assert 'Gross margin excluding regulatory credits' in html and 'holding costs fixed' in html
    for label, change in [
        ('Total automotive revenues', 'Total automotive and services revenues'),
        ('AutomotiveRegulatoryCreditsMember', 'RevenueMember'),
        ('Automotive regulatory credits', 'Regulatory obligations'),
        ('</tr><tr>', '</tr></tbody></table><table><tbody><tr>'),
        ('>8</ix:nonFraction>', '>108</ix:nonFraction>'),
    ]:
        assert 'Gross margin excluding' not in drivers_html(_drivers(xml.replace(label, change)))


def test_concentration_percent_requires_unit_benchmark_and_compatible_duration():
    benchmark = _context('benchmark', 'SalesRevenueNet').replace('ProductOrServiceAxis', 'ConcentrationRiskByBenchmarkAxis')
    no_date = _context('point', 'SalesRevenueNet', start=None, end='2025-06-30').replace(
        'ProductOrServiceAxis', 'ConcentrationRiskByBenchmarkAxis')
    xml = _filing(benchmark + no_date + '<x:unit id="ratio"><x:measure>x:pure</x:measure></x:unit>'
                  + _fact('g:ConcentrationRiskPercentage1', 'benchmark', 20, 'sales-share', 'ratio').replace(
                      'scale="3"', 'scale="-2"')
                  + _fact('g:ConcentrationRiskPercentage1', 'point', 21, 'wrong-instant', 'ratio').replace(
                      'scale="3"', 'scale="-2"'))
    html = drivers_html(_drivers(xml))
    assert 'Concentration risk (%)' in html and '#sales-share' in html and '>20</a>' in html
    assert 'wrong-instant' not in html
    assert 'sales-share' not in drivers_html(_drivers(xml.replace('ConcentrationRiskByBenchmarkAxis', 'OtherAxis')))
    assert 'sales-share' not in drivers_html(_drivers(xml.replace('scale="-2"', 'scale="2"')))


def test_extension_name_alone_cannot_establish_unchanged_kpi_definition():
    prior = _context('old-assets', None, start=None, end='2025-06-30')
    xml = _filing(prior + _fact('co:PlatformAssets', 'old-assets', 33, 'old-basis'))
    drivers = _drivers(xml)
    item, comparison = next(row for row in drivers.rows if row[0].fact_id == 'assets')
    assert comparison is None and item.value == 42000
    assert 'scope unverified' in item.label
    assert 'prior-conv' in drivers_html(drivers)  # Matching standardized sales still compare.


def test_goods_only_revenue_does_not_become_segment_operating_margin():
    html = drivers_html(_drivers(_filing().replace('g:Revenues', 'g:SalesRevenueGoodsNet')))
    assert '25.00%' not in html and 'goods sales' in html
    assert '80,000' in html and '74,000' in html


def test_prior_quarter_must_itself_meet_direct_quarter_duration():
    doc = _filing().replace('2026-04-01', '2026-03-27').replace('2025-04-01', '2025-03-15')
    html = drivers_html(_drivers(doc))
    assert '80,000' in html and 'prior-conv' not in html
