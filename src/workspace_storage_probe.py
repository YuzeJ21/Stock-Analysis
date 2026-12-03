"""Operator checks on intended private volumes, using disposable probe files only."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory


PROJECT_ROOT = Path(__file__).resolve().parent.parent
BOUNDARY = (
    'Storage capability checks only. Real OIDC, source permissions, hosting, '
    'retention, backup/restore and application rollback require separate verification.'
)
_LOCK_CHILD = """
import fcntl, os, sys
descriptor = os.open(sys.argv[1], int(sys.argv[2]))
try:
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(23)
finally:
    os.close(descriptor)
"""
_AUDIT_WRITE_CHILD = """
from src.workspace_audit import append_workspace_audit
append_workspace_audit(request_id='0' * 32, principal_id=None, workspace_id=None,
    resource='saved_workspace_state', action='read', outcome='allowed', reason_code='allowed')
"""
_AUDIT_READ_CHILD = """
import sys
from src.workspace_audit import read_workspace_audit
rows = read_workspace_audit(sys.argv[1])
if (len(rows) != 1 or rows[0]['request_id'] != '0' * 32
        or rows[0]['sequence'] != 1 or rows[0]['reason_code'] != 'allowed'
        or rows[0]['principal_id'] is not None or rows[0]['workspace_id'] is not None):
    sys.exit(24)
"""


def _private_directory(value):
    path = Path(value)
    if (not path.is_absolute() or path != path.resolve(strict=True)
            or any(part.is_symlink() for part in (path, *path.parents))):
        raise ValueError('Canonical directory required')
    info = path.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
            or PROJECT_ROOT in (path, *path.parents)
            or any((part / '.git').exists() or (part / '.git').is_symlink()
                for part in (path, *path.parents))):
        raise ValueError('Private directory outside Git required')
    return path


def _child(source, *arguments, environment=None, expected=0):
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(PROJECT_ROOT)}
    if environment:
        env.update(environment)
    result = subprocess.run([sys.executable, '-B', '-c', source, *map(str, arguments)],
        cwd=PROJECT_ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    if result.returncode != expected:
        raise RuntimeError('Storage child check failed')


def _check_lock(descriptor, path, flags):
    import fcntl

    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    _child(_LOCK_CHILD, path, flags, expected=23)
    fcntl.flock(descriptor, fcntl.LOCK_UN)
    _child(_LOCK_CHILD, path, flags)


def _lock_probe(directory):
    path = directory / 'lock'
    flags = os.O_RDWR | os.O_NOFOLLOW
    descriptor = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        _check_lock(descriptor, path, flags)
    finally:
        os.close(descriptor)


def _directory_lock_probe(directory):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(directory, flags)
    try:
        _check_lock(descriptor, directory, flags)
    finally:
        os.close(descriptor)


def _write_synced(path, contents):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as handle:
        if handle.write(contents) != len(contents):
            raise OSError('Incomplete probe write')
        handle.flush()
        os.fsync(handle.fileno())


def _publication_probe(directory):
    pending, published = directory / 'pending', directory / 'published'
    _write_synced(pending, b'original-storage-probe')
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.link(pending, published.name, dst_dir_fd=descriptor, follow_symlinks=False)
        left, right = pending.stat(), published.stat()
        if ((left.st_dev, left.st_ino) != (right.st_dev, right.st_ino)
                or left.st_nlink != 2 or published.read_bytes() != b'original-storage-probe'):
            raise OSError('Hard-link publication unavailable')
        try:
            os.link(pending, published.name, dst_dir_fd=descriptor, follow_symlinks=False)
        except FileExistsError:
            return
    finally:
        os.close(descriptor)
    raise OSError('Existing publication was not held')


def _replacement_probe(directory):
    replacement, published = directory / 'replacement', directory / 'published'
    _write_synced(replacement, b'replaced-storage-probe')
    os.replace(replacement, published)
    if (published.read_bytes() != b'replaced-storage-probe'
            or (directory / 'pending').read_bytes() != b'original-storage-probe'):
        raise OSError('Replacement did not preserve separate immutable input')


def _directory_sync(directory):
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _audit_probe(directory):
    path = directory / 'probe.sqlite3'
    _child(_AUDIT_WRITE_CHILD, environment={'STOCK_RESEARCH_WORKSPACE_AUDIT_DB': str(path)})
    _child(_AUDIT_READ_CHILD, path)


def check_workspace_storage(research_root=None, audit_directory=None, *, run_probe=False):
    """Never open real research or audit records; inspect paths before any probe writes."""
    report = dict(schema_version='workspace-storage-probe-v1',
        mode='probe' if run_probe else 'inspection', status='held', checks=[], boundary=BOUNDARY)
    current = 'private_separate_directories'
    try:
        if research_root is None or audit_directory is None or os.name != 'posix':
            raise ValueError('Explicit POSIX storage directories required')
        research, audit = _private_directory(research_root), _private_directory(audit_directory)
        if research == audit or research in audit.parents or audit in research.parents:
            raise ValueError('Separate non-overlapping directories required')
        report['checks'].append(dict(name=current, status='passed'))
        if not run_probe:
            report['status'] = 'probe_required'
            return report
        current = 'disposable_directories'
        with ExitStack() as stack:
            volumes = [(label, Path(stack.enter_context(TemporaryDirectory(
                prefix='.workspace-storage-probe-', dir=root))))
                for label, root in (('research', research), ('audit', audit))]
            for label, directory in volumes:
                lock_checks = [('cross_process_lock', _lock_probe)]
                if label == 'research':
                    lock_checks.append(('cross_process_directory_lock', _directory_lock_probe))
                for name, operation in (*lock_checks,
                        ('immutable_publication', _publication_probe),
                        ('synced_replacement', _replacement_probe), ('directory_sync', _directory_sync)):
                    current = label + '_' + name
                    operation(directory)
                    report['checks'].append(dict(name=current, status='passed'))
            current = 'audit_committed_record_reopened'
            _audit_probe(volumes[1][1])
            report['checks'].append(dict(name=current, status='passed'))
            current = 'probe_cleanup'
        report['checks'].append(dict(name=current, status='passed'))
        report['status'] = 'passed'
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError, ImportError):
        report['checks'].append(dict(name=current, status='failed'))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--research-root', help='Existing canonical service-owned 0700 research directory')
    parser.add_argument('--audit-directory', help='Existing separate canonical service-owned 0700 audit directory')
    parser.add_argument('--run-probe', action='store_true',
        help='Write and remove disposable private probe directories on both volumes')
    args = parser.parse_args(argv)
    report = check_workspace_storage(args.research_root, args.audit_directory, run_probe=args.run_probe)
    print(json.dumps(report, sort_keys=True))
    return 0 if report['status'] == 'passed' else 2


if __name__ == '__main__':
    raise SystemExit(main())
