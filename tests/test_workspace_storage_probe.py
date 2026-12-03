"""Intended-volume checks must preserve stores and avoid readiness overclaims."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

from src import workspace_storage_probe as probe


@pytest.fixture
def volumes(tmp_path):
    root = tmp_path.resolve()
    research, audit = root / 'research-private-marker', root / 'audit-private-marker'
    for directory in (research, audit):
        directory.mkdir(mode=0o700)
    (research / 'saved-note.json').write_bytes(b'private-original-research')
    (audit / 'access.sqlite3').write_bytes(b'private-original-audit')
    return research, audit


def files(root):
    return {str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob('*') if path.is_file()}


def test_inspection_requires_probe_and_changes_no_bytes_or_environment(volumes):
    research, audit = volumes
    before, env = files(research.parent), dict(os.environ)
    report = probe.check_workspace_storage(research, audit)
    assert report['status'] == 'probe_required' and report['mode'] == 'inspection'
    assert report['checks'] == [dict(name='private_separate_directories', status='passed')]
    assert files(research.parent) == before and dict(os.environ) == env
    assert sorted(path.name for path in research.iterdir()) == ['saved-note.json']


def test_actual_volume_primitives_and_audit_restart_preserve_existing_stores(volumes):
    research, audit = volumes
    before, env = files(research.parent), dict(os.environ)
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'passed'
    assert [row['name'] for row in report['checks']] == [
        'private_separate_directories',
        'research_cross_process_lock', 'research_cross_process_directory_lock',
        'research_immutable_publication',
        'research_synced_replacement', 'research_directory_sync',
        'audit_cross_process_lock', 'audit_immutable_publication',
        'audit_synced_replacement', 'audit_directory_sync',
        'audit_committed_record_reopened', 'probe_cleanup',
    ]
    assert all(row['status'] == 'passed' for row in report['checks'])
    assert files(research.parent) == before and dict(os.environ) == env
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))


@pytest.mark.parametrize('change', ['missing', 'relative', 'unsafe_mode', 'same',
    'nested_audit', 'nested_research', 'symlink', 'symlink_parent', 'git_root', 'git_child',
    'broken_git_link', 'foreign_owner'])
def test_invalid_destinations_are_held_before_any_probe_write(volumes, monkeypatch, change):
    research, audit = volumes
    if change == 'missing':
        research = research / 'missing'
    elif change == 'relative':
        research = Path('relative-private-marker')
    elif change == 'unsafe_mode':
        research.chmod(0o755)
    elif change == 'same':
        audit = research
    elif change in {'nested_audit', 'nested_research'}:
        parent = research if change == 'nested_audit' else audit
        child = parent / 'nested'
        child.mkdir(mode=0o700)
        if change == 'nested_audit':
            audit = child
        else:
            research = child
    elif change in {'symlink', 'symlink_parent'}:
        link = research.parent / 'linked'
        link.symlink_to(research if change == 'symlink' else research.parent, target_is_directory=True)
        research = link if change == 'symlink' else link / research.name
    elif change in {'git_root', 'git_child'}:
        (research / '.git').write_text('gitdir: marker')
        if change == 'git_child':
            child = research / 'child'
            child.mkdir(mode=0o700)
            research = child
    elif change == 'broken_git_link':
        (research / '.git').symlink_to(research / 'missing-git')
    else:
        original = os.getuid()
        monkeypatch.setattr(probe.os, 'getuid', lambda: original + 1)
    monkeypatch.setattr(probe, 'TemporaryDirectory', lambda **_: pytest.fail('Rejected path was probed'))
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'held'
    assert report['checks'][-1] == dict(name='private_separate_directories', status='failed')


def test_installed_project_root_is_held_even_without_git_metadata(volumes, monkeypatch):
    research, audit = volumes
    monkeypatch.setattr(probe, 'PROJECT_ROOT', research)
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'held'
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))


@pytest.mark.parametrize('syscall,check', [('link', 'research_immutable_publication'),
    ('replace', 'research_synced_replacement'), ('fsync', 'research_immutable_publication')])
def test_unsupported_filesystem_calls_hold_and_preserve_real_files(volumes, monkeypatch, syscall, check):
    research, audit = volumes
    before = files(research.parent)

    def unavailable(*_args, **_kwargs):
        raise OSError('unsupported filesystem private-marker')

    monkeypatch.setattr(probe.os, syscall, unavailable)
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'held' and report['checks'][-1]['name'] == check
    assert files(research.parent) == before
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))
    assert 'private-marker' not in json.dumps(report)


@pytest.mark.parametrize('operation,failed_check', [
    ('_lock_probe', 'research_cross_process_lock'),
    ('_publication_probe', 'research_immutable_publication'),
    ('_replacement_probe', 'research_synced_replacement'),
    ('_directory_sync', 'research_directory_sync'),
    ('_audit_probe', 'audit_committed_record_reopened'),
])
def test_failed_capability_is_held_and_disposable_files_are_removed(volumes, monkeypatch, operation, failed_check):
    research, audit = volumes
    before = files(research.parent)

    def fail(*_):
        raise OSError('sensitive-storage-path-and-token-marker')

    monkeypatch.setattr(probe, operation, fail)
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'held'
    assert report['checks'][-1] == dict(name=failed_check, status='failed')
    assert files(research.parent) == before
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))
    assert 'sensitive-storage' not in json.dumps(report)


def test_lock_child_timeout_is_held_and_cleaned(volumes, monkeypatch):
    research, audit = volumes

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(['private-marker'], 5)

    monkeypatch.setattr(probe.subprocess, 'run', timeout)
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'held'
    assert report['checks'][-1]['name'] == 'research_cross_process_lock'
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))
    assert 'private-marker' not in json.dumps(report)


def test_lock_probe_detects_filesystem_that_does_not_exclude_other_processes(volumes, monkeypatch):
    research, audit = volumes
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: subprocess.CompletedProcess([], 0))
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'held'
    assert report['checks'][-1]['name'] == 'research_cross_process_lock'


def test_research_volume_holds_if_directory_locks_are_unsupported(volumes, monkeypatch):
    import fcntl

    research, audit = volumes
    before = files(research.parent)
    flock = fcntl.flock

    def regular_file_locks_only(descriptor, operation):
        fd = descriptor if isinstance(descriptor, int) else descriptor.fileno()
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError('Directory locks are unsupported')
        return flock(descriptor, operation)

    monkeypatch.setattr(fcntl, 'flock', regular_file_locks_only)
    report = probe.check_workspace_storage(research, audit, run_probe=True)

    assert report['status'] == 'held'
    assert report['checks'][-2:] == [
        dict(name='research_cross_process_lock', status='passed'),
        dict(name='research_cross_process_directory_lock', status='failed'),
    ]
    assert files(research.parent) == before
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))


def test_research_volume_holds_if_descriptor_relative_links_are_unsupported(volumes, monkeypatch):
    research, audit = volumes
    before = files(research.parent)
    link = os.link

    def path_links_only(*args, dst_dir_fd=None, **kwargs):
        if dst_dir_fd is not None:
            raise OSError('Descriptor-relative links are unsupported')
        return link(*args, **kwargs)

    monkeypatch.setattr(os, 'link', path_links_only)
    report = probe.check_workspace_storage(research, audit, run_probe=True)

    assert report['status'] == 'held'
    assert report['checks'][-1] == dict(name='research_immutable_publication', status='failed')
    assert files(research.parent) == before
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))


def test_optimized_child_still_rejects_a_different_audit_record(volumes, monkeypatch):
    from src import workspace_audit

    _, audit = volumes
    path = audit / 'different-record.sqlite3'
    monkeypatch.setenv(workspace_audit.AUDIT_DB_ENV, str(path))
    workspace_audit.append_workspace_audit(request_id='1' * 32, principal_id=None, workspace_id=None,
        resource='saved_workspace_state', action='read', outcome='allowed', reason_code='allowed')
    with pytest.raises(RuntimeError, match='Storage child check failed'):
        probe._child(probe._AUDIT_READ_CHILD, path, environment={'PYTHONOPTIMIZE': '1'})


def test_cleanup_error_cannot_report_a_successful_probe(volumes, monkeypatch):
    research, audit = volumes
    original = probe.TemporaryDirectory

    class CleanupError:
        def __init__(self, **kwargs):
            self.directory = original(**kwargs)

        def __enter__(self):
            return self.directory.__enter__()

        def __exit__(self, *args):
            self.directory.__exit__(*args)
            raise OSError('private-cleanup-error-marker')

    monkeypatch.setattr(probe, 'TemporaryDirectory', CleanupError)
    report = probe.check_workspace_storage(research, audit, run_probe=True)
    assert report['status'] == 'held'
    assert report['checks'][-1] == dict(name='probe_cleanup', status='failed')
    assert 'private-cleanup-error' not in json.dumps(report)
    assert not list(research.parent.rglob('.workspace-storage-probe-*'))


@pytest.mark.parametrize('run_probe,expected', [(False, 2), (True, 0)])
def test_cli_is_explicit_and_output_does_not_disclose_storage_paths(volumes, run_probe, expected):
    research, audit = volumes
    args = [sys.executable, '-B', '-m', 'src.workspace_storage_probe',
        '--research-root', str(research), '--audit-directory', str(audit)]
    if run_probe:
        args.append('--run-probe')
    result = subprocess.run(args, cwd=probe.PROJECT_ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == expected and result.stderr == ''
    report = json.loads(result.stdout)
    assert report['status'] == ('passed' if run_probe else 'probe_required')
    assert 'private-marker' not in result.stdout and str(research.parent) not in result.stdout
    assert 'separate verification' in report['boundary']


def test_missing_inputs_are_held_and_default_exit_is_nonzero(capsys):
    assert probe.main([]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'held'
    assert len(report['checks']) == 1
