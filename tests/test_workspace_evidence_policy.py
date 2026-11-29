"""Retained trials require exact, current server grants before research I/O."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from src import online_research_context_store as snapshots
from src import workspace_authorization as access
from src.hosted_access_control import WorkspaceAction, WorkspaceResource
from src.workspace_audit import read_workspace_audit
from src.workspace_evidence_policy import parse_retained_evidence_policy
from tests.test_online_research_context_store import context
from tests.test_workspace_authorized_storage import protected_store


SCOPE = dict(profile_key='workspace-alpha', ticker='FICT', sec_cik='0000001234')


def grant_for(snapshot):
    return dict(snapshot_id=snapshot['snapshot_id'], ticker=snapshot['ticker'], sec_cik=snapshot['sec_cik'],
        review_ref='synthetic-source-scope-review', approved_uses=['retain', 'display', 'replay'],
        expires_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat())


@pytest.fixture
def retained_store(protected_store):
    root, config, claims, publish, _ = protected_store
    approved = snapshots.save_research_context(context(profile_key=SCOPE['profile_key']), **SCOPE)
    other = snapshots.save_research_context(context(profile_key=SCOPE['profile_key'], notes={'thesis': 'Unapproved field'}), **SCOPE)
    config['schema_version'] = 'research-workspace-access-v2'
    for workspace in config['workspaces'].values():
        workspace['evidence_policy'] = dict(mode='retained_only', grants=[])
    policy = config['workspaces']['alpha']['evidence_policy']
    policy['grants'] = [grant_for(approved)]
    publish()
    return root, config, claims, publish, policy, approved, other


def test_exact_approved_context_reopens_and_unapproved_history_is_excluded(retained_store):
    _, _, _, _, _, approved, _ = retained_store
    assert snapshots.load_research_context(approved['snapshot_id'], **SCOPE) == approved
    assert snapshots.list_research_contexts(**SCOPE) == [approved]
    index = snapshots.list_research_context_scopes(SCOPE['profile_key'])
    assert not index['errors'] and index['scopes'][0]['snapshot_count'] == 1
    assert index['scopes'][0]['latest_snapshot_id'] == approved['snapshot_id']


def test_unapproved_snapshot_is_denied_before_any_research_file_read(retained_store, monkeypatch):
    _, _, _, _, _, _, other = retained_store
    monkeypatch.setattr(snapshots, '_read', lambda *_: pytest.fail('Unapproved snapshot was read'))
    with pytest.raises(access.WorkspaceAccessDenied) as caught:
        snapshots.load_research_context(other['snapshot_id'], **SCOPE)
    assert caught.value.reason == 'evidence_scope_unapproved'


def test_corrupt_unapproved_file_cannot_hide_approved_history(retained_store):
    root, _, _, _, _, approved, other = retained_store
    file = next(root.rglob(other['snapshot_id'] + '.json'))
    file.write_text('broken unapproved research')
    assert snapshots.list_research_contexts(**SCOPE) == [approved]
    assert not snapshots.list_research_context_scopes(SCOPE['profile_key'])['errors']


@pytest.mark.parametrize('change', ['expiry', 'revoked', 'foreign_ticker', 'foreign_cik'])
def test_expired_removed_and_wrong_scope_grants_hold_replay(retained_store, monkeypatch, change):
    _, _, _, publish, policy, approved, _ = retained_store
    if change == 'expiry':
        policy['grants'][0]['expires_at'] = '2000-01-01T00:00:00Z'
    elif change == 'revoked':
        policy['grants'].clear()
    else:
        policy['grants'][0]['ticker' if change == 'foreign_ticker' else 'sec_cik'] = (
            'OTHER' if change == 'foreign_ticker' else '0000009999')
    publish()
    monkeypatch.setattr(snapshots, '_read', lambda *_: pytest.fail('Denied evidence was read'))
    with pytest.raises(access.WorkspaceAccessDenied):
        snapshots.load_research_context(approved['snapshot_id'], **SCOPE)
    assert snapshots.list_research_contexts(**SCOPE) == []


@pytest.mark.parametrize('change', ['grant_revoked', 'membership_revoked', 'expiry'])
def test_rechecks_permission_after_reading_before_returning_content(retained_store, monkeypatch, change):
    _, config, _, publish, policy, approved, _ = retained_store
    original = snapshots._read

    def read_and_revoke(*args):
        result = original(*args)
        if change == 'grant_revoked':
            policy['grants'].clear()
        elif change == 'membership_revoked':
            config['workspaces']['alpha']['members'][0]['active'] = False
        else:
            policy['grants'][0]['expires_at'] = '2000-01-01T00:00:00Z'
        publish()
        return result

    monkeypatch.setattr(snapshots, '_read', read_and_revoke)
    with pytest.raises(access.WorkspaceAccessDenied):
        snapshots.load_research_context(approved['snapshot_id'], **SCOPE)


def test_empty_policy_is_a_valid_empty_workspace(retained_store, monkeypatch):
    _, _, _, publish, policy, _, _ = retained_store
    policy['grants'].clear()
    publish()
    monkeypatch.setattr(snapshots, '_read', lambda *_: pytest.fail('Empty policy read research'))
    assert snapshots.list_research_contexts(**SCOPE) == []
    assert snapshots.list_research_context_scopes(SCOPE['profile_key']) == dict(scopes=[], errors=[])


def test_expired_scopes_do_not_consume_the_monitor_limit(retained_store):
    _, _, _, publish, policy, approved, _ = retained_store
    expired = dict(policy['grants'][0], snapshot_id='f' * 64, ticker='AAA', expires_at='2000-01-01T00:00:00Z')
    policy['grants'].append(expired)
    publish()
    index = snapshots.list_research_context_scopes(SCOPE['profile_key'], limit=1)
    assert not index['errors']
    assert index['scopes'][0]['latest_snapshot_id'] == approved['snapshot_id']


@pytest.mark.parametrize('action', [WorkspaceAction.APPEND, WorkspaceAction.UPDATE, WorkspaceAction.EXPORT])
@pytest.mark.parametrize('role', ['editor', 'owner'])
def test_retained_trial_holds_mutations_for_editors_and_owners(retained_store, action, role):
    _, config, _, publish, _, _, _ = retained_store
    config['workspaces']['alpha']['members'][0]['role'] = role
    publish()
    with pytest.raises(access.WorkspaceAccessDenied) as caught:
        access.require_workspace_access(SCOPE['profile_key'], action)
    assert caught.value.reason in {'evidence_read_only', 'role_action_denied'}


def test_snapshot_save_and_current_collection_are_held_before_work(retained_store, monkeypatch):
    from src import company_workbench_ui as workbench

    monkeypatch.setattr(snapshots, '_context', lambda *_: pytest.fail('Save proceeded into research'))
    monkeypatch.setattr(workbench, 'get_company_sec_annual_preview', lambda *_a, **_k: pytest.fail('SEC collection attempted'))
    with pytest.raises(access.WorkspaceAccessDenied):
        snapshots.save_research_context({}, **SCOPE)
    with pytest.raises(access.WorkspaceAccessDenied) as caught:
        workbench.load_workbench_observations('FICT', {}, refresh_financials=True, refresh_prices=True)
    assert caught.value.reason == 'evidence_acquisition_held'


def test_current_notes_and_sec_records_are_outside_retained_context_grants(retained_store):
    with pytest.raises(access.WorkspaceAccessDenied):
        access.require_workspace_access(SCOPE['profile_key'], resource=WorkspaceResource.RESEARCH_RECORD)


def test_retained_denial_is_audited_without_source_or_record_identifiers(retained_store, monkeypatch):
    root, _, _, _, _, _, other = retained_store
    with pytest.raises(access.WorkspaceAccessDenied):
        snapshots.load_research_context(other['snapshot_id'], **SCOPE)
    import os
    events = read_workspace_audit(os.environ['STOCK_RESEARCH_WORKSPACE_AUDIT_DB'])
    assert events[-1]['reason_code'] == 'evidence_scope_unapproved'
    assert all(other['snapshot_id'] not in str(event) for event in events)
    monkeypatch.setenv('STOCK_RESEARCH_WORKSPACE_AUDIT_DB', str(root / 'missing-parent' / 'audit' / 'events.sqlite'))
    with pytest.raises(access.WorkspaceAccessDenied) as caught:
        snapshots.load_research_context(other['snapshot_id'], **SCOPE)
    assert caught.value.reason == 'audit_unavailable'


@pytest.mark.parametrize('change', ['missing_policy', 'wrong_mode', 'duplicate', 'missing_use',
    'unknown_use', 'mixed_use_types', 'missing_review', 'bad_expiry', 'naive_expiry',
    'bad_id', 'bad_ticker', 'bad_cik', 'extra_field', 'grant_limit'])
def test_malformed_server_policy_denies_the_workspace(retained_store, change):
    _, config, _, publish, policy, _, _ = retained_store
    row = policy['grants'][0]
    if change == 'missing_policy':
        config['workspaces']['alpha'].pop('evidence_policy')
    elif change == 'wrong_mode':
        policy['mode'] = 'live'
    elif change == 'duplicate':
        policy['grants'].append(deepcopy(row))
    elif change == 'missing_use':
        row['approved_uses'].remove('retain')
    elif change == 'unknown_use':
        row['approved_uses'].append('export')
    elif change == 'mixed_use_types':
        row['approved_uses'].append({})
    elif change == 'missing_review':
        row['review_ref'] = ''
    elif change == 'bad_expiry':
        row['expires_at'] = True
    elif change == 'naive_expiry':
        row['expires_at'] = '2026-12-01T00:00:00'
    elif change == 'bad_id':
        row['snapshot_id'] = '../outside'
    elif change == 'bad_ticker':
        row['ticker'] = '../OTHER'
    elif change == 'bad_cik':
        row['sec_cik'] = '0000000000'
    elif change == 'extra_field':
        row['live_allowed'] = True
    else:
        policy['grants'] *= 101
    publish()
    with pytest.raises(access.WorkspaceAccessDenied) as caught:
        access.selected_workspace_session()
    assert caught.value.reason == 'workspace_configuration_unavailable'


def test_parser_keeps_expiry_and_exact_review_scope(retained_store):
    _, _, _, _, policy, approved, _ = retained_store
    grant = parse_retained_evidence_policy(policy)[0]
    assert grant.snapshot_id == approved['snapshot_id']
    assert grant.review_ref == 'synthetic-source-scope-review'
