"""Owner trial routes replay exact approved contexts without collection."""
from copy import deepcopy
import pytest

from src.online_research_context_store import save_research_context
from tests.test_workspace_authorization_browser import (
    _absent, _workspace_server, _write_json, workspace_evidence,
)
from tests.test_private_pilot_rehearsal_browser import (
    CIK, TICKER, _files, _monitor, _page, _protected, _scope, _settle, _workbench, browser,
)
from tests.test_workspace_evidence_policy import grant_for


@pytest.mark.parametrize('width,height', [(1440, 1000), (390, 844)], ids=['desktop', 'phone'])
def test_retained_owner_trial_replays_returns_and_enforces_revocation(
    browser, workspace_evidence, tmp_path, width, height
):
    engine, expect = browser
    store, config_file, config, cases = workspace_evidence
    approved, note = cases['alpha']
    foreign, foreign_note = cases['beta']
    unapproved_context = deepcopy(approved['context'])
    unapproved_context['notes_summary']['current_thesis'] = 'Unapproved retained research marker.'
    unapproved = save_research_context(unapproved_context, **_scope(store, 'workspace-alpha'))
    config['schema_version'] = 'research-workspace-access-v2'
    config['workspaces']['alpha']['members'][0]['role'] = 'owner'
    for key, workspace in config['workspaces'].items():
        workspace['evidence_policy'] = dict(mode='retained_only', grants=[grant_for(cases[key][0])])
    policy = config['workspaces']['alpha']['evidence_policy']
    _write_json(config_file, config)
    original, protected = _files(store), _protected()

    with _workspace_server(tmp_path / 'retained-server', config_file, 'alpha', 'alice') as address, \
         _page(engine, address, width, height) as page:
        page.goto(address + '/?mode=research&page=company-workbench&ticker=FICT&online=1')
        expect(page.get_by_role('heading', name='Approved saved research', exact=True)).to_be_visible()
        expect(page.get_by_role('button', name='Research company', exact=True)).to_have_count(0)
        page.get_by_role('button', name='Open approved observation', exact=True).click()
        expect(page.get_by_text(note, exact=True)).to_be_visible()
        expect(page.get_by_role('link', name='Open current research', exact=True)).to_have_count(0)
        expect(page.get_by_role('button', name='Confirm and save', exact=True)).to_have_count(0)
        expect(page.get_by_role('button', name='Fetch FX reference', exact=True)).to_have_count(0)
        _settle(page, width)
        _absent(page, expect, foreign_note, 'Unapproved retained research marker.')
        page.get_by_role('button', name='Open Monitor', exact=True).click()
        expect(page.get_by_role('heading', name='Monitor', exact=True)).to_be_visible()
        expect(page.get_by_role('button', name='Reopen exact saved research', exact=True)).to_be_visible()
        page.reload()
        page.get_by_role('button', name='Reopen exact saved research', exact=True).click()
        expect(page.get_by_text(note, exact=True)).to_be_visible()
        assert approved['snapshot_id'] in page.url
        _settle(page, width)

        for record in (unapproved, foreign):
            page.goto(address + _workbench(record['snapshot_id'], section='notes'))
            expect(page.get_by_text('Approved saved research is unavailable.', exact=False)).to_be_visible()
            _absent(page, expect, note, foreign_note, 'Unapproved retained research marker.')
            _settle(page, width)

        page.goto(address + _workbench(approved['snapshot_id'], section='notes')
            + '&research_baseline=' + unapproved['snapshot_id'])
        expect(page.get_by_text('Approved saved research is unavailable.', exact=False)).to_be_visible()
        _absent(page, expect, note, 'Unapproved retained research marker.')

        policy['grants'][0]['expires_at'] = '2000-01-01T00:00:00Z'
        _write_json(config_file, config)
        page.goto(address + _workbench(approved['snapshot_id'], section='notes'))
        expect(page.get_by_text('Approved saved research is unavailable.', exact=False)).to_be_visible()
        _absent(page, expect, note)

        policy['grants'] = [grant_for(approved)]
        _write_json(config_file, config)
        page.reload()
        expect(page.get_by_text(note, exact=True)).to_be_visible()
        policy['grants'].clear()
        _write_json(config_file, config)
        page.reload()
        expect(page.get_by_text('Approved saved research is unavailable.', exact=False)).to_be_visible()
        _absent(page, expect, note)
        page.goto(address + _monitor(approved['snapshot_id']))
        expect(page.get_by_role('heading', name='Monitor', exact=True)).to_be_visible()
        expect(page.get_by_role('button', name='Reopen exact saved research', exact=True)).to_have_count(0)
        _absent(page, expect, note, foreign_note, 'Unapproved retained research marker.')
        _settle(page, width)

    assert _files(store) == original
    assert _protected() == protected
