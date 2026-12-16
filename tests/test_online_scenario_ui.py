"""Scenario comparisons and held observations through the actual Streamlit controls."""
from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from src.online_research_tools import run_online_scenario
from test_online_research_tools import context, parameters


def _app():
    import streamlit as st
    from src.online_research_tools_ui import _scenario

    _scenario(st, st.session_state['observations'], 'sandbox')


def _rendered(app):
    return '\n'.join(item.value for item in app.markdown)


def _workbench(source):
    app = AppTest.from_function(_app, default_timeout=10)
    app.session_state['observations'] = source
    app.run()
    assert not app.exception
    return app


def test_reverse_sensitivity_and_session_cases_follow_last_run_and_isolate_sources():
    source = context()
    before = deepcopy(source)
    app = _workbench(source)
    assert 'Reported revenue' in _rendered(app) and '0000001234-26-000001' in _rendered(app)
    assert 'Revenue growth by FCFF margin' not in _rendered(app)
    target = run_online_scenario(source, dict(parameters(), revenue_growth=.08))['enterprise_value']
    next(n for n in app.number_input if n.label.startswith('Reverse DCF')).set_value(target).run()
    app.button(key='sandbox:run').click().run()
    assert not app.exception
    assert next(m.value for m in app.metric if m.label == 'Implied FCFF margin') == '20%'
    assert 'Revenue growth by FCFF margin' in _rendered(app)
    assert 'Discount rate by terminal growth' in _rendered(app)
    assert 'Cash flows under the selected assumptions' in _rendered(app)
    assert _rendered(app).count('class="selected"') == 2
    app.button(key='sandbox:assign-case').click().run()
    assert '<th scope="col">Base</th>' in _rendered(app)
    for label, margin in (('Bear', 8.), ('Bull', 25.)):
        app.number_input(key='sandbox:input:fcf_margin').set_value(margin).run()
        assert not any(b.key == 'sandbox:assign-case' for b in app.button)
        assert any('Recalculate your edited' in i.value for i in app.info)
        app.button(key='sandbox:run').click().run()
        app.radio(key='sandbox:case-label').set_value(label).run()
        app.button(key='sandbox:assign-case').click().run()
        assert not app.exception and f'<th scope="col">{label}</th>' in _rendered(app)
    cases = app.session_state['sandbox:cases']
    assert cases['Bear']['enterprise_value'] < cases['Base']['enterprise_value'] < cases['Bull']['enterprise_value']
    assert app.session_state['observations'] == before
    app.session_state['observations'] = dict(source, source_revision='f'*64)
    app.run()
    assert not app.exception and not app.metric
    assert 'Your cases' not in _rendered(app)
    assert any('Online inputs changed' in w.value for w in app.warning)
    app.button(key='sandbox:run').click().run()
    assert 'Your cases' not in _rendered(app)
    app.button(key='sandbox:assign-case').click().run()
    assert len(app.session_state['sandbox:cases']) == 1
    app.button(key='sandbox:clear-cases').click().run()
    assert not app.exception and 'Your cases' not in _rendered(app)
    assert 'sandbox:cases' not in app.session_state


@pytest.mark.parametrize('field', ['profile_key', 'ticker', 'sec_cik'])
def test_same_revision_cannot_expose_another_issuer_or_profile(field):
    source = context()
    app = _workbench(source)
    app.session_state['sandbox:result'] = dict(run_online_scenario(source, parameters()), **{field:'other'})
    app.run()
    assert not app.exception and not app.metric
    assert not any(b.key == 'sandbox:assign-case' for b in app.button)


def test_limit_explanation_and_sector_exclusion_are_visible():
    source = context()
    app = _workbench(source)
    next(n for n in app.number_input if n.label.startswith('Reverse DCF')).set_value(999999.).run()
    app.button(key='sandbox:run').click().run()
    assert not app.exception and any('model limit of 45%' in i.value for i in app.info)
    assert not any(m.label == 'Implied FCFF margin' for m in app.metric)

    source['scenario_base'].update(status='excluded', reason='financial_sector_operating_company_dcf_excluded')
    app = _workbench(source)
    assert not any(n.label.startswith('Reverse DCF') for n in app.number_input)
    app.button(key='sandbox:run').click().run()
    assert not app.exception and not app.metric
    assert any('financial sector operating company dcf excluded' in i.value for i in app.info)
    assert 'Revenue growth by FCFF margin' not in _rendered(app)
