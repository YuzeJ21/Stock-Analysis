from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import pytest
from streamlit.testing.v1 import AppTest

from src import personal_setup as setup
from src.personal_research_list import load_research_list, remove_research_issuer
from test_personal_research_list import add_reviewed
from test_sec_company_discovery import _payload


NOW = datetime(2026, 12, 15, 15, tzinfo=timezone.utc)
TARGETS = {'FICT': '0000001234', 'DEMO': '0000005678'}
ROWS = [[1234, 'Fict Services', 'FICT', 'Nasdaq'], [5678, 'Demo Network', 'DEMO', 'NYSE']]


def _config(root, pairs=TARGETS):
    path = root / 'data' / 'local' / 'initial_companies.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pairs))
    path.chmod(0o600)
    return path


def _check(root, rows=ROWS, calls=None, profile='local'):
    def fetch(url, agent):
        assert url == setup.directory.SEC_COMPANY_DIRECTORY_URL and agent == 'Test user'
        if calls is not None:
            calls.append(url)
        return _payload(rows), {}
    return setup.check_initial_companies(profile, project_root=root, user_agent='Test user', fetcher=fetch, as_of=NOW)


def _confirm(root, preview, profile='local', when=NOW):
    return setup.confirm_initial_companies(preview, profile, project_root=root, as_of=when)


def test_single_directory_observation_explicit_confirmation_and_saved_order(tmp_path):
    _config(tmp_path)
    calls = []
    preview = _check(tmp_path, calls=calls)
    assert len(calls) == 1 and not (tmp_path / 'outputs').exists()
    assert [row.title for row in preview.additions] == ['Fict Services', 'Demo Network']
    saved = _confirm(tmp_path, preview)
    assert saved == preview.additions == load_research_list('local', project_root=tmp_path)
    assert not load_research_list('default', project_root=tmp_path)
    assert all(row.origin == 'sec_directory' for row in saved)
    assert not _check(tmp_path).additions
    with pytest.raises(ValueError):
        _confirm(tmp_path, preview)


@pytest.mark.parametrize('rows,status', [
    ([ROWS[0], [789, 'Other Company', 'FICT', 'NYSE']], 'Ambiguous association'),
    ([[100, 'Different Company', 'FICT', 'NYSE']], 'Different SEC issuer'),
    ([[1234, 'Same company, different shares', 'FICT.A', 'NYSE']], 'No exact ticker'),
    ([[1234, 'FICT title match', 'XYZ', 'NYSE']], 'No exact ticker'),
    ([], 'No exact ticker'),
])
def test_only_exact_unambiguous_pairs_are_added(tmp_path, rows, status):
    _config(tmp_path)
    preview = _check(tmp_path, [*rows, ROWS[1]])
    assert preview.matches[0].status == status
    assert [v.ticker for v in _confirm(tmp_path, preview)] == ['DEMO']


def test_local_config_and_session_scope_isolation(tmp_path):
    calls = []
    path = _config(tmp_path)
    with pytest.raises(ValueError):
        _check(tmp_path, profile='default', calls=calls)
    preview = _check(tmp_path)
    for profile in ['default', 'local/..']:
        with pytest.raises(ValueError):
            _confirm(tmp_path, preview, profile=profile)
    for pairs in [{'AAAA':'0000001234', 'BBBB':'0000001234'}, {'FOO': '0000000000'},
                  {'lower':'0000001234'}, {'AAA':None}, {}]:
        _config(tmp_path, pairs)
        with pytest.raises(ValueError):
            _check(tmp_path, calls=calls)
    _config(tmp_path)
    path.chmod(0o644)
    with pytest.raises(ValueError):
        _check(tmp_path, calls=calls)
    path.rename(path.parent / 'alt')
    path.symlink_to(path.parent / 'alt')
    with pytest.raises(OSError):
        _check(tmp_path, calls=calls)
    assert not calls and not (tmp_path / 'outputs').exists()


@pytest.mark.parametrize('reason', ['changed', 'changed_back', 'over_capacity', 'renamed', 'stale',
                                     'bad_receipt', 'forged_title', 'offline_save'])
def test_ineligible_batch_never_overwrites_membership(tmp_path, reason, monkeypatch):
    _config(tmp_path)
    add_reviewed(tmp_path, 'AMD')
    if reason == 'over_capacity':
        monkeypatch.setattr(setup, 'MAX_TRACKED_ISSUERS', 2)
    preview = _check(tmp_path)
    if reason in ('changed', 'changed_back'):
        rows = add_reviewed(tmp_path, 'DUK')
        if reason == 'changed_back':
            remove_research_issuer('local', rows[-1].sec_cik, project_root=tmp_path)
    elif reason == 'renamed':
        _config(tmp_path, {'DEMO': '0000005678'})
    elif reason == 'bad_receipt':
        preview = replace(preview, raw=_payload(ROWS[:1]))
    elif reason == 'forged_title':
        first = preview.matches[0]
        forged = replace(first, issuer=replace(first.issuer, title='Unverified name'))
        preview = replace(preview, matches=(forged, preview.matches[1]))
    elif reason == 'offline_save':
        def fail(*args, **kwargs):
            raise OSError('disk offline')
        monkeypatch.setattr('src.personal_research_list.os.replace', fail)
    destination = tmp_path / 'outputs' / 'local' / 'personal-research-lists' / 'local.json'
    before = destination.read_bytes()
    with pytest.raises((ValueError, OSError)):
        _confirm(tmp_path, preview, when=NOW + timedelta(hours=25) if reason=='stale' else NOW)
    assert before == destination.read_bytes()
    assert not list(destination.parent.glob('*.tmp'))


def _app():
    import streamlit as st
    from pathlib import Path
    from src.personal_setup import render_personal_setup
    from src.personal_research_list import load_research_list
    root = Path(st.session_state['test_root'])
    tracked = load_research_list('local', project_root=root)
    render_personal_setup(st, 'local', project_root=root, tracked=tracked)
    for entry in tracked:
        st.caption(entry.ticker)


def test_ui_opt_in_single_request_then_confirm_and_reload(tmp_path, monkeypatch):
    calls = []
    _config(tmp_path)
    monkeypatch.setenv('SEC_USER_AGENT', 'Test user')
    def fetch(url, agent):
        calls.append(url)
        return _payload(ROWS), {}
    monkeypatch.setattr(setup.directory, '_fetch_raw', fetch)
    app = AppTest.from_function(_app, default_timeout=20)
    app.session_state['test_root'] = str(tmp_path)
    app.run()
    assert not app.exception and len(app.button) == 1 and not calls
    app.button[0].click().run()
    assert not app.exception and len(app.button) == 2 and len(calls) == 1
    assert not (tmp_path / 'outputs').exists()
    app.run()
    assert len(calls) == 1
    app.button[1].click().run()
    assert not app.exception and len(calls) == 1 and not app.button
    assert [item.value for item in app.caption] == ['FICT', 'DEMO']


def test_failed_retry_revokes_prior_confirmation(tmp_path, monkeypatch):
    _config(tmp_path)
    monkeypatch.setenv('SEC_USER_AGENT', 'Test user')
    calls = []
    def fetch(url, agent):
        calls.append(url)
        if len(calls) > 1:
            raise OSError('offline')
        return _payload(ROWS), {}
    monkeypatch.setattr(setup.directory, '_fetch_raw', fetch)
    app = AppTest.from_function(_app, default_timeout=20)
    app.session_state['test_root'] = str(tmp_path)
    app.run().button[0].click().run()
    assert not app.exception and len(app.button) == 2
    app.button[0].click().run()
    assert not app.exception and app.warning and len(app.button) == 1
    assert len(calls) == 2 and not (tmp_path / 'outputs').exists()


@pytest.mark.parametrize("error,expected", [
    (TimeoutError("private address"), "timed out"),
    (ConnectionError("private address"), "Check your network"),
    (OSError("private address"), "could not be verified"),
])
def test_shortlist_failure_is_actionable_without_disclosing_request(tmp_path, monkeypatch, error, expected):
    _config(tmp_path)
    monkeypatch.setenv('SEC_USER_AGENT', 'Test user')

    def offline(url, agent):
        raise error

    monkeypatch.setattr(setup.directory, '_fetch_raw', offline)
    app = AppTest.from_function(_app, default_timeout=20)
    app.session_state['test_root'] = str(tmp_path)
    app.run().button[0].click().run()
    assert not app.exception and len(app.warning) == 1
    message = app.warning[0].value
    assert expected in message and "No companies were added" in message
    assert "private address" not in message and "Test user" not in message
    assert not (tmp_path / "outputs").exists()
