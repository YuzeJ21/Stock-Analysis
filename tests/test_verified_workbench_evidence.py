"""Use normalized fixture observations and the real local snapshot store."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import re

import pytest
from streamlit.testing.v1 import AppTest

from src.commercial_source_rights import load_source_rights_registry
from src.online_research_context_store import load_research_context, save_research_context
from src.verified_workbench_evidence import (
    SavedIssuerSelection,
    compare_saved_company_evidence,
    current_filing_report,
)
from test_online_research_tools import NOW, context, financial, reseal_inventory


def _annual_and_quarterly_context():
    view = financial()
    # Bind both normalized histories to the shared observation, as a live refresh does.
    view = json.loads(json.dumps(view).replace('2026-10-30T12:00:00Z', '2026-10-30T18:00:00Z'))
    return context(view)


def _other_issuer(first, ticker='MOCK', cik='0000005678'):
    raw = json.dumps(first).replace('FICT', ticker).replace('0000001234', cik)
    result = json.loads(raw.replace('/edgar/data/1234/', f'/edgar/data/{int(cik)}/'))
    result['filing_inventory'] = reseal_inventory(result['filing_inventory'])
    return result


def _staggered_issuer(first):
    result = _other_issuer(first)
    dates = {'2025-01-01': '2024-12-29', '2025-12-31': '2025-12-27',
             '2025-07-01': '2025-06-29', '2025-09-30': '2025-09-28'}
    result = json.loads(re.sub('|'.join(dates), lambda match: dates[match.group()], json.dumps(result)))
    result['filing_inventory'] = reseal_inventory(result['filing_inventory'])
    result['business_trend']['periods'] = [row for row in result['business_trend']['periods'] if row['current']]
    latest_annual, latest_quarter = result['business_trend']['periods']
    latest_annual['fields']['revenue']['value'] = 171.25
    latest_quarter['fields']['revenue']['value'] = 147
    return result


def _save(context, tmp_path):
    scope = {key: context[key] for key in ('profile_key', 'ticker', 'sec_cik')}
    saved = save_research_context(context, project_root=tmp_path, **scope)
    return SavedIssuerSelection(saved['ticker'], saved['sec_cik'], saved['snapshot_id'])


def test_comparison_uses_exact_verified_saved_scopes_and_filing_sources(tmp_path):
    a = _annual_and_quarterly_context()
    b = _other_issuer(a)
    left, right = _save(a, tmp_path), _save(b, tmp_path)
    _, comparisons = compare_saved_company_evidence('personal', left, right, project_root=tmp_path)
    annual, other_annual, rows = comparisons[0]
    assert annual.duration == other_annual.duration == ('annual', '2025-01-01', '2025-12-31')
    assert ('Revenue', 150, 150, '') in rows
    assert annual.source_url == 'https://www.sec.gov/Archives/edgar/data/1234/000000123426000001/annual.htm'
    assert other_annual.source_url == 'https://www.sec.gov/Archives/edgar/data/5678/000000567826000001/annual.htm'
    restated = next(period for period, _, _ in comparisons if period.end == '2024-12-31')
    assert restated.source_url == annual.source_url and restated.facts['revenue'].value == 120
    assert any(period.kind == 'quarterly' for period, _, _ in comparisons)
    with pytest.raises((OSError, ValueError)):
        compare_saved_company_evidence('another-profile', left, right, project_root=tmp_path)


def test_comparison_holds_mismatched_dates_reporting_units_and_concepts(tmp_path):
    a = _annual_and_quarterly_context()
    b = _other_issuer(a)
    latest, middle, earliest = b['business_trend']['periods'][-1:-4:-1]
    latest['period_start'] = '2025-07-02'
    for fact in latest['fields'].values():
        fact['period_start'] = latest['period_start']
    middle['currency'] = 'CAD'
    for fact in middle['fields'].values():
        fact['unit'] = 'CAD'
    earliest['fields']['revenue']['concept'] = 'RevenueFromContractWithCustomerExcludingAssessedTax'
    available, comparisons = compare_saved_company_evidence(
        'personal', _save(a, tmp_path), _save(b, tmp_path), project_root=tmp_path,
    )
    assert any(period.start == '2025-07-02' for period in available[1])
    rows_by_end = {period.end: rows for period, _, rows in comparisons}
    assert '2025-09-30' not in rows_by_end
    assert ('Revenue', None, None, 'Reporting currencies differ') in rows_by_end['2025-06-30']
    assert ('Revenue', None, None, 'Filing concepts or taxonomies differ') in rows_by_end['2025-03-31']
    assert ('Operating income', 10, 10, '') in rows_by_end['2025-03-31']


def test_export_includes_only_permitted_current_filing_evidence(tmp_path):
    current = _annual_and_quarterly_context()
    current['notes'] = {'headline': 'PRIVATE notes sentinel'}
    current['price_context'] = {'vendor': 'HELD price sentinel'}
    inventory = current['filing_inventory']['latest']
    filename, content = current_filing_report(current, as_of=NOW)
    report = content.decode()
    assert filename == 'FICT-verified-filing-evidence.html'
    assert inventory['annual']['source_url'] in report and inventory['quarterly']['source_url'] in report
    assert '13.3%' in report and '10.0%' in report
    assert '2025-04-01' not in report and '2024-12-31' not in report
    assert 'PRIVATE notes sentinel' not in report and 'HELD price sentinel' not in report
    assert '>Revenue<' not in report and '150.0' not in report and '<script' not in report
    assert current_filing_report(current, as_of=NOW + timedelta(hours=25)) is None
    selection = _save(current, tmp_path)
    snapshot = load_research_context(selection.snapshot_id, profile_key='personal', ticker=selection.ticker,
                                     sec_cik=selection.sec_cik, project_root=tmp_path)
    assert current_filing_report(snapshot, as_of=NOW) is None


def test_export_holds_unresolved_or_unapproved_inputs():
    current = _annual_and_quarterly_context()
    unresolved = deepcopy(current)
    for state in unresolved['filing_coverage']['current'].values():
        state['status'] = 'amendment_unresolved'
    assert current_filing_report(unresolved, as_of=NOW) is None
    for period in current['business_trend']['periods']:
        if 'operating_income' in period['fields']:
            period['fields']['operating_income']['rights_status'] = 'personal_inspection_only'
    _, held = current_filing_report(current, as_of=NOW)
    assert b'Operating margin held' in held and b'<strong>Operating margin:' not in held


def test_export_requires_redistribution_permission(monkeypatch):
    registry = dict(load_source_rights_registry())
    source = registry['sec_companyfacts']
    monkeypatch.setattr('src.verified_workbench_evidence.load_source_rights_registry', lambda: registry)
    registry['sec_companyfacts'] = replace(source, redistribution='held')
    assert current_filing_report(_annual_and_quarterly_context(), as_of=NOW) is None


@pytest.mark.parametrize('mode', ('hosted', 'commercial'))
def test_nonpersonal_workspace_cannot_compare_or_export(tmp_path, monkeypatch, mode):
    current = _annual_and_quarterly_context()
    other = _other_issuer(current)
    left, right = _save(current, tmp_path), _save(other, tmp_path)
    if mode == 'hosted':
        monkeypatch.setattr('src.verified_workbench_evidence.protected_workspace_mode', lambda: True)
    else:
        monkeypatch.setenv('COMMERCIAL_RESEARCH_MODE', 'commercial')
    assert current_filing_report(current, as_of=NOW) is None
    with pytest.raises(ValueError, match='personal workspace'):
        compare_saved_company_evidence('personal', left, right, project_root=tmp_path)


def _comparison_app(tmp_path, *fixtures):
    for fixture in fixtures:
        _save(fixture, tmp_path)
    app = AppTest.from_string(f'''
import streamlit as st
from src.verified_workbench_evidence import render_saved_company_comparison
render_saved_company_comparison(st, profile_key='personal', project_root={str(tmp_path)!r})
''', default_timeout=10)
    app.session_state['saved-company-comparison'] = True
    return app.run()


def test_streamlit_comparison_switches_both_issuer_selections(tmp_path):
    first = _annual_and_quarterly_context()
    app = _comparison_app(tmp_path, first, _other_issuer(first), _other_issuer(first, 'THIRD', '0000009876'))
    app.selectbox(key='saved-compare-first:personal').select('MOCK · CIK 0000005678').run()
    app.selectbox(key='saved-compare-second:personal').select('THIRD · CIK 0000009876').run()
    assert not app.exception
    assert len(app.table) == 6
    source_links = [element.value for element in app.markdown if '/Archives/edgar/' in element.value]
    assert any('/edgar/data/5678/' in source for source in source_links)
    assert any('/edgar/data/9876/' in source for source in source_links)
    assert all('/edgar/data/1234/' not in source for source in source_links)


def test_streamlit_own_periods_show_staggered_dates_and_follow_issuer_selection(tmp_path):
    first = _annual_and_quarterly_context()
    third = _other_issuer(first, 'THIRD', '0000009876')
    app = _comparison_app(tmp_path, first, _staggered_issuer(first), third)
    app.selectbox(key='saved-compare-first:personal').select('FICT · CIK 0000001234').run()
    app.selectbox(key='saved-compare-second:personal').select('MOCK · CIK 0000005678').run()
    assert 'No verified annual or direct-quarter periods' in app.info[0].value
    assert not app.table

    app.toggle(key='saved-compare-own-periods:personal').set_value(True).run()
    assert not app.exception and 'fiscal dates differ' in app.info[0].value
    assert len(app.table) == 2
    assert app.table[0].value['Reported'][0] == '150.0 USD'
    assert app.table[1].value['Reported'][0] == '171.25 USD'
    assert {'Filing definition', 'Measure', 'Reported'} == set(app.table[0].value.columns)
    assert '**2025-01-01 to 2025-12-31**' in [element.value for element in app.markdown]
    assert '**2024-12-29 to 2025-12-27**' in [element.value for element in app.markdown]
    assert any('/edgar/data/5678/000000567826000001/annual.htm' in element.value for element in app.markdown)

    app.radio(key='saved-compare-own-period-kind:personal').set_value('quarterly').run()
    assert '**2025-06-29 to 2025-09-28**' in [element.value for element in app.markdown]
    assert app.table[1].value['Reported'].tolist() == ['147 USD', '13 USD', 'Held', 'Held']
    app.selectbox(key='saved-compare-second:personal').select('THIRD · CIK 0000009876').run()
    assert not app.exception
    assert not any('/edgar/data/5678/' in element.value for element in app.markdown)
    assert any('/edgar/data/9876/000000987625000003/quarter.htm' in element.value for element in app.markdown)
    assert '**2025-06-29 to 2025-09-28**' not in [element.value for element in app.markdown]
    assert app.table[1].value['Reported'][0] == '130 USD'


@pytest.mark.parametrize('mismatch', ['currency', 'definition'])
def test_streamlit_own_periods_keep_individual_values_while_matched_amounts_are_held(tmp_path, mismatch):
    first = _annual_and_quarterly_context()
    second = _other_issuer(first)
    right = next(row for row in second['business_trend']['periods'] if row['kind'] == 'annual' and row['current'])
    if mismatch == 'currency':
        right['currency'] = 'CAD'
        for fact in right['fields'].values():
            fact['unit'] = 'CAD'
        expected_reported = '150.0 CAD'
        expected_definition = 'us-gaap · Revenues'
        expected_gap = 'Reporting currencies differ'
    else:
        right['fields']['revenue']['concept'] = 'RevenueFromContractWithCustomerExcludingAssessedTax'
        expected_reported = '150.0 USD'
        expected_definition = 'us-gaap · RevenueFromContractWithCustomerExcludingAssessedTax'
        expected_gap = 'Filing concepts or taxonomies differ'
    app = _comparison_app(tmp_path, first, second)
    revenue = app.table[0].value.iloc[0]
    assert revenue['FICT · CIK 0000001234'] == revenue['MOCK · CIK 0000005678'] == 'Held'
    assert revenue['Evidence gap'] == expected_gap

    app.toggle(key='saved-compare-own-periods:personal').set_value(True).run()
    assert not app.exception
    assert len(app.table) == 2
    assert app.table[0].value['Reported'][0] == '150.0 USD'
    assert app.table[1].value['Reported'][0] == expected_reported
    assert app.table[1].value['Filing definition'][0] == expected_definition
    assert any(f'Some matched amounts are held. {expected_gap}.' == element.value for element in app.caption)


def test_streamlit_own_periods_holds_stale_or_corrupt_second_receipt(tmp_path):
    first = _annual_and_quarterly_context()
    second = _other_issuer(first)
    proof = next(receipt for receipt in second['source_receipts'] if receipt['source'] == 'companyfacts_identity')
    proof['observed_at'] = (NOW - timedelta(hours=25)).isoformat()
    app = _comparison_app(tmp_path, first, second)
    app.toggle(key='saved-compare-own-periods:personal').set_value(True).run()
    assert not app.exception
    assert len(app.table) == 1
    assert app.table[0].value['Reported'][0] == '150.0 USD'
    assert any('No verified filing facts' in element.value for element in app.info)
    assert not any('/edgar/data/5678/' in element.value for element in app.markdown)

    saved = _save(second, tmp_path)
    snapshot_path = next(tmp_path.rglob(f'{saved.snapshot_id}.json'))
    snapshot_path.write_bytes(b'corrupt fixture snapshot')
    app.run()
    assert not app.exception and not app.table
    assert any('saved issuer scopes could not be verified' in element.value for element in app.warning)
    assert any('two distinct issuers' in element.value for element in app.caption)


def test_streamlit_comparison_selects_exact_saved_versions_in_both_views(tmp_path):
    first = _annual_and_quarterly_context()
    second = _other_issuer(first)
    first_old = _save(first, tmp_path)
    second_old = _save(second, tmp_path)
    first_update = deepcopy(first)
    annual = next(row for row in first_update['business_trend']['periods'] if row['kind'] == 'annual' and row['current'])
    annual['fields']['revenue']['value'] = 184
    first_latest = _save(first_update, tmp_path)
    second_held = {**second, 'status': 'withheld'}
    second_latest = _save(second_held, tmp_path)
    app = _comparison_app(tmp_path)
    left_key = 'saved-compare-first-version:personal:0000001234:FICT'
    right_key = 'saved-compare-second-version:personal:0000005678:MOCK'
    assert app.selectbox(key=left_key).value == first_latest.snapshot_id
    assert app.selectbox(key=right_key).value == second_latest.snapshot_id
    assert any('Latest saved' in text and second_latest.snapshot_id[:12] in text and 'UTC' in text
               for text in app.selectbox(key=right_key).options)
    assert not app.table
    assert any('MOCK' in caption.value and 'no eligible' in caption.value for caption in app.caption)

    app.selectbox(key=right_key).select(second_old.snapshot_id).run()
    assert app.table[0].value['FICT · CIK 0000001234'][0] == '184 USD'
    assert app.table[0].value['MOCK · CIK 0000005678'][0] == '150.0 USD'
    app.selectbox(key=left_key).select(first_old.snapshot_id).run()
    assert app.table[0].value['FICT · CIK 0000001234'][0] == '150.0 USD'
    app.toggle(key='saved-compare-own-periods:personal').set_value(True).run()
    assert len(app.table) == 2 and app.table[0].value['Reported'][0] == '150.0 USD'
    app.selectbox(key=left_key).select(first_latest.snapshot_id).run()
    assert app.table[0].value['Reported'][0] == '184 USD'
    assert app.selectbox(key=right_key).value == second_old.snapshot_id
    assert not app.exception


def test_streamlit_comparison_reopens_selected_issuers_versions_and_fiscal_period(tmp_path):
    base = _annual_and_quarterly_context()
    first = _other_issuer(base)
    second = _other_issuer(base, 'THIRD', '0000009876')
    first_old = _save(first, tmp_path)
    second_old = _save(second, tmp_path)
    for issuer in (first, second):
        revised = deepcopy(issuer)
        quarter = next(row for row in revised['business_trend']['periods']
                       if row['kind'] == 'quarterly' and row['current'])
        quarter['fields']['revenue']['value'] = 184
        _save(revised, tmp_path)
    app = _comparison_app(tmp_path, base)
    app.selectbox(key='saved-compare-first:personal').select('MOCK · CIK 0000005678').run()
    app.selectbox(key='saved-compare-second:personal').select('THIRD · CIK 0000009876').run()
    left_key = 'saved-compare-first-version:personal:0000005678:MOCK'
    right_key = 'saved-compare-second-version:personal:0000009876:THIRD'
    app.selectbox(key=left_key).select(first_old.snapshot_id).run()
    app.selectbox(key=right_key).select(second_old.snapshot_id).run()
    app.toggle(key='saved-compare-own-periods:personal').set_value(True).run()
    app.radio(key='saved-compare-own-period-kind:personal').set_value('quarterly').run()

    app.session_state['saved-company-comparison'] = False
    app.run()
    assert not app.table
    app.session_state['saved-company-comparison'] = True
    app.run()

    assert not app.exception
    assert app.selectbox(key='saved-compare-first:personal').value == 'MOCK · CIK 0000005678'
    assert app.selectbox(key='saved-compare-second:personal').value == 'THIRD · CIK 0000009876'
    assert app.selectbox(key=left_key).value == first_old.snapshot_id
    assert app.selectbox(key=right_key).value == second_old.snapshot_id
    assert app.radio(key='saved-compare-own-period-kind:personal').value == 'quarterly'
    assert [table.value['Reported'][0] for table in app.table] == ['130 USD', '130 USD']

    app.session_state['saved-company-comparison'] = False
    app.run()
    next(tmp_path.rglob(f'{second_old.snapshot_id}.json')).unlink()
    app.session_state['saved-company-comparison'] = True
    app.run()
    assert not app.exception and not app.table
    assert app.selectbox(key=right_key).value == second_old.snapshot_id
    assert any('A selected snapshot is unavailable' in warning.value for warning in app.warning)


def test_streamlit_comparison_uses_newest_version_until_a_version_is_selected(tmp_path):
    first = _annual_and_quarterly_context()
    _save(first, tmp_path)
    first_latest = _save({**first, 'source_revision': 'revised-source-receipt'}, tmp_path)
    app = _comparison_app(tmp_path, _other_issuer(first))
    left_key = 'saved-compare-first-version:personal:0000001234:FICT'
    assert app.selectbox(key=left_key).value == first_latest.snapshot_id

    revised = deepcopy(first)
    annual = next(row for row in revised['business_trend']['periods'] if row['kind'] == 'annual' and row['current'])
    annual['fields']['revenue']['value'] = 184
    new_latest = _save(revised, tmp_path)
    app.run()

    assert not app.exception
    assert app.selectbox(key=left_key).value == new_latest.snapshot_id
    assert app.table[0].value['FICT · CIK 0000001234'][0] == '184 USD'


def test_streamlit_comparison_does_not_replace_missing_version_or_corrupt_issuer(tmp_path):
    first = _annual_and_quarterly_context()
    second = _other_issuer(first)
    second_old = _save(second, tmp_path)
    second_latest = _save({**second, 'source_revision': 'revised-source-receipt'}, tmp_path)
    app = _comparison_app(tmp_path, first, _other_issuer(first, 'THIRD', '0000009876'))
    right_key = 'saved-compare-second-version:personal:0000005678:MOCK'
    app.selectbox(key=right_key).select(second_old.snapshot_id).run()
    assert len(app.table) == 6
    next(tmp_path.rglob(f'{second_old.snapshot_id}.json')).unlink()
    app.run()
    assert not app.exception and not app.table
    assert app.selectbox(key=right_key).value == second_old.snapshot_id
    assert any('A selected snapshot is unavailable' in warning.value for warning in app.warning)

    app.selectbox(key=right_key).select(second_latest.snapshot_id).run()
    assert len(app.table) == 6
    next(tmp_path.rglob(f'{second_latest.snapshot_id}.json')).write_bytes(b'corrupt fixture snapshot')
    app.run()
    assert not app.exception and not app.table
    assert app.selectbox(key='saved-compare-second:personal').value == 'MOCK · CIK 0000005678'
    assert any('saved issuer scopes could not be verified' in warning.value for warning in app.warning)
    assert any('Choose two distinct available issuers' in warning.value for warning in app.warning)


def test_streamlit_workbench_sources_wires_current_download_and_stale_hold():
    dated = _annual_and_quarterly_context()
    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')
    current = json.loads(json.dumps(dated).replace('2026-10-30T18:00:00', now))
    current['filing_inventory'] = reseal_inventory(current['filing_inventory'])

    def sources_app(research_context):
        return AppTest.from_string(f'''
import streamlit as st
from src.online_research_tools_ui import render_online_tools
render_online_tools(st, 'sources', {{'research_context': {research_context!r}}})
''', default_timeout=10).run()

    current_app = sources_app(current)
    assert not current_app.exception
    download, = current_app.get('download_button')
    assert download.proto.label == 'Download verified filing evidence' and download.proto.url.endswith('.html')
    dated_app = sources_app(dated)
    assert not dated_app.exception and not dated_app.get('download_button')
    assert any('export is held' in element.value for element in dated_app.caption)
