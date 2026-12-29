"""Verify a Local Research profile or explicitly copy it to a new private directory."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager, suppress
from hashlib import sha256
import os
from pathlib import Path
import shutil
import stat
import sys


@contextmanager
def _open_directory(path, *, parent=None):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _require_private(info, mode):
    if (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode
            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
        raise ValueError("Restore entries must be owner-only directories (0700) and single-link files (0600).")


def _add_entry(receipt, path, kind, content=b""):
    relative_name = path.as_posix().encode("utf-8")
    receipt.update(len(relative_name).to_bytes(8, "big") + relative_name + kind + content)


def _file_hash(parent, name, initial, *, verify_permissions, separate_copy):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(initial, opened):
            raise ValueError("A local profile entry changed during the read. Pause edits and retry.")
        if verify_permissions:
            _require_private(opened, 0o600)
        if separate_copy and opened.st_nlink != 1:
            raise ValueError("A separate copy requires single-link files. Make a fresh copy and retry.")
        content = sha256()
        while chunk := stream.read(1024 * 1024):
            content.update(chunk)
        if opened.st_ctime_ns != os.fstat(stream.fileno()).st_ctime_ns:
            raise ValueError("A local profile entry changed during the read. Pause edits and retry.")
    return content.digest()


def _scan_directory(descriptor, path, receipt, *, verify_permissions, separate_copy):
    initial = os.fstat(descriptor)
    if verify_permissions:
        _require_private(initial, 0o700)
    _add_entry(receipt, path, b"D")
    file_count = 0
    for name in sorted(os.listdir(descriptor)):
        info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            with _open_directory(name, parent=descriptor) as child:
                file_count += _scan_directory(child, path / name, receipt, verify_permissions=verify_permissions,
                                              separate_copy=separate_copy)
        elif stat.S_ISREG(info.st_mode):
            content = _file_hash(descriptor, name, info, verify_permissions=verify_permissions,
                                 separate_copy=separate_copy)
            _add_entry(receipt, path / name, b"F", content)
            file_count += 1
        else:
            raise ValueError("Local profile entries must be regular files or directories. Symbolic links are unsafe.")
    if initial.st_ctime_ns != os.fstat(descriptor).st_ctime_ns:
        raise ValueError("A local profile directory changed during the read. Pause edits and retry.")
    return file_count


def _source_locations(source_root: Path, root: Path, directory: int) -> list[os.stat_result]:
    """Check physical directory identities without reading the live profile's files."""
    with _open_directory(source_root) as source:
        original, copy = source_root.resolve(strict=True), root.resolve(strict=True)
        if (original.is_relative_to(copy) or copy.is_relative_to(original)
                or os.path.samestat(os.fstat(source), os.fstat(directory))):
            raise ValueError("Choose a separate copy outside the original checkout.")
        locations = []
        for name in ("data", "outputs"):
            with _open_directory(name, parent=source) as parent:
                with _open_directory("local", parent=parent) as profile:
                    locations.append(os.fstat(profile))
        return locations


def fingerprint_local_profile(
    root: Path, *, verify_permissions: bool = False, source_root: Path | None = None,
) -> tuple[int, str]:
    """Retain the runbook's path and content fingerprint for both local roots."""
    receipt = sha256()
    file_count = 0
    separate_copy = source_root is not None
    with _open_directory(root if separate_copy else root.resolve(strict=True)) as directory:
        locations = _source_locations(source_root, root, directory) if source_root is not None else []
        for name in ("data", "outputs"):
            with _open_directory(name, parent=directory) as parent:
                with _open_directory("local", parent=parent) as profile:
                    if any(os.path.samestat(os.fstat(profile), original) for original in locations):
                        raise ValueError("The copy shares a private directory with the original checkout.")
                    file_count += _scan_directory(profile, Path(name, "local"), receipt,
                                                  verify_permissions=verify_permissions, separate_copy=separate_copy)
    return file_count, receipt.hexdigest()


def _discard_created(parent, name, created):
    # Never follow a replacement or recursively remove files we did not create.
    with suppress(OSError):
        if os.path.samestat(created, os.stat(name, dir_fd=parent, follow_symlinks=False)):
            remove = os.rmdir if stat.S_ISDIR(created.st_mode) else os.unlink
            remove(name, dir_fd=parent)


def backup_local_profile(root: Path, destination: Path) -> tuple[int, str]:
    """Copy only the two private trees, then recheck both against the original fingerprint."""
    parent = destination.parent.absolute()
    if any(path.is_symlink() for path in (parent, *parent.parents)):
        raise ValueError("Choose a backup location without symbolic links.")
    parent = parent.resolve(strict=True)
    if not destination.name or destination.name == ".." or any(
        path.samefile(base) for base in (root, Path(__file__).parents[1]) for path in (parent, *parent.parents)
    ):
        raise ValueError("Choose a new backup directory outside the original checkout.")

    with ExitStack() as handles, ExitStack() as rollback:
        def make_private_directory(parent_fd, name):
            os.mkdir(name, mode=0o700, dir_fd=parent_fd)
            created = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            rollback.callback(_discard_created, parent_fd, name, created)
            directory = handles.enter_context(_open_directory(name, parent=parent_fd))
            if not os.path.samestat(created, os.fstat(directory)):
                raise ValueError("Backup directory changed during creation.")
            _require_private(created, 0o700)
            return directory

        def copy_contents(source, target):
            for name in os.listdir(source):
                entry = os.stat(name, dir_fd=source, follow_symlinks=False)
                if stat.S_ISDIR(entry.st_mode):
                    with _open_directory(name, parent=source) as child:
                        copy_contents(child, make_private_directory(target, name))
                    continue
                if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                    raise ValueError("Backups require regular, single-link files and directories.")
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=source), "rb") as incoming:
                    opened = os.fstat(incoming.fileno())
                    if not os.path.samestat(entry, opened) or opened.st_nlink != 1:
                        raise ValueError("The source changed during backup. Pause edits and retry.")
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                    with os.fdopen(os.open(name, flags, 0o600, dir_fd=target), "wb") as output:
                        created = os.fstat(output.fileno())
                        rollback.callback(_discard_created, target, name, created)
                        _require_private(created, 0o600)
                        shutil.copyfileobj(incoming, output)
                        output.flush()
                        os.fsync(output.fileno())

        source = handles.enter_context(_open_directory(root))
        parent_fd = handles.enter_context(_open_directory(parent))
        before = fingerprint_local_profile(root)
        target = make_private_directory(parent_fd, destination.name)
        for name in ("data", "outputs"):
            with _open_directory(name, parent=source) as outer, _open_directory("local", parent=outer) as profile:
                copy_contents(profile, make_private_directory(make_private_directory(target, name), "local"))
        if not os.path.samestat(os.fstat(target), destination.lstat()):
            raise ValueError("Backup directory changed during the copy.")
        copied = fingerprint_local_profile(destination, verify_permissions=True, source_root=root)
        if before != copied or before != fingerprint_local_profile(root):
            raise ValueError("The profile or backup changed. Pause edits and retry with a new destination.")
        rollback.pop_all()
        return copied


def _verify_positions(root):
    """Exercise Monitor's private readers without rendering financial records."""
    import fcntl

    from src.holdings_alert_rules import load_rules
    from src.holdings_benchmarks import verify_benchmark_histories
    from src.holdings_business_store import load_measure_guidance, load_readings
    from src.holdings_candidate_criteria import history as candidate_criteria
    from src.holdings_capital_history import history as capital_assumptions
    from src.holdings_daily_session import bookmarks
    from src.holdings_demand_history import _now as scenario_now, load as load_scenarios
    from src.holdings_events import announcements
    from src.holdings_expectations import expectations
    from src.holdings_first_estimates import first_estimates
    from src.holdings_gap_memory import history as gap_interpretations
    from src.holdings_guidance import saved_guidance
    from src.holdings_hurdle_store import saved_hurdles
    from src.holdings_kpi_review import _load as load_kpi_choices
    from src.holdings_measure_guidance import original_target
    from src.holdings_portfolio_tests import verify_history
    from src.holdings_profile import load_position_profile
    from src.holdings_question_history import history as question_history
    from src.holdings_research_priority import LinkedPriority, load_priorities
    from src.holdings_review_inbox import _progress as load_review_progress
    from src.holdings_filing_followups import load_follow_ups
    from src.holdings_test_review_store import load_test_reviews, original_filing_review
    from src.personal_refresh_store import load_refresh
    from src.personal_research_list import _list_directory, load_research_list

    tracked = load_research_list("local", project_root=root)
    profile = load_position_profile("local", tracked, project_root=root)
    if not profile.history:
        raise ValueError("No saved position history")
    if profile.unmatched:
        raise ValueError("Unmatched latest sheet")
    # Even after a list edit, the cache can hold split and filing restrictions.
    # Monitor accepts a missing cache but must be able to reopen an existing one.
    load_refresh("local", tracked, project_root=root)
    histories = verify_benchmark_histories(profile_key="local", project_root=root)
    # Optional files can contain choices and events for previously held issuers.
    load_kpi_choices(root)
    load_readings(root)
    guides, _ = load_measure_guidance(root)
    announcements(root)
    estimates, _ = expectations(root)
    if any(e.measure_ref and original_target(e, guides) is None for e in estimates):
        raise ValueError("Missing original operating target")
    filings, _, _, _ = load_follow_ups(root)
    if any(e.filing_review_ref and original_filing_review(e, filings) is None for e in estimates):
        raise ValueError("Missing original filing review")
    saved_guidance(root)
    saved_hurdles(root)
    capital_assumptions(root)
    question_history(root)
    now = scenario_now()
    load_scenarios(root, now)
    load_rules(root)
    first_estimates(root)
    gap_interpretations(root)
    candidate_criteria(root)
    bookmarks(root)
    load_test_reviews(root)
    load_test_reviews(root, kpi=True)
    priorities, _ = load_priorities(root, now)
    origins = [(p.origin, p.holding.key, p.saved_at) for p in priorities if isinstance(p, LinkedPriority)]
    with _list_directory(root) as directory:
        if directory is None:
            raise ValueError("Missing private portfolio directory")
        fcntl.flock(directory, fcntl.LOCK_SH)
        verify_history(directory, now, origins)
        load_review_progress(directory)
    return len(profile.history), histories


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check Local Research recovery or create a verified private copy.", allow_abbrev=False,
    )
    parser.add_argument("--root", type=Path, required=True, help="Root containing data/local and outputs/local.")
    parser.add_argument("--backup-to", type=Path, metavar="NEW_DIRECTORY",
                        help="Copy to a new directory on owner-verified encrypted storage outside this checkout.")
    parser.add_argument("--expected-sha256", help="Fingerprint recorded before the backup.")
    parser.add_argument(
        "--source-root", type=Path,
        help="Original checkout. Check that --root is a separate copy with no hard-linked files. "
             "Contents are checked against --expected-sha256 even if the original has changed. "
             "This does not check encryption or a separate physical disk.",
    )
    parser.add_argument("--verify-restore", action="store_true", help="Also verify restored ownership and permissions.")
    parser.add_argument("--verify-positions", action="store_true",
                        help="With --verify-restore, check positions, Monitor evidence, benchmark histories, "
                             "KPI choices, operating measures, earnings dates, expectations, guidance, "
                             "valuation assumptions, portfolio tests, reading progress and research priorities.")
    args = parser.parse_args(argv)
    expected = args.expected_sha256
    if args.backup_to is not None and (args.verify_restore or args.source_root is not None or expected is not None):
        parser.error("--backup-to cannot be combined with verification options")
    if expected is not None and (len(expected) != 64 or any(c not in "0123456789abcdefABCDEF" for c in expected)):
        parser.error("--expected-sha256 must contain 64 hexadecimal characters")
    if args.verify_restore and expected is None:
        parser.error("--verify-restore requires --expected-sha256")
    if args.verify_positions and not args.verify_restore:
        parser.error("--verify-positions requires --verify-restore")
    if args.source_root is not None and expected is None:
        parser.error("--source-root requires --expected-sha256")

    try:
        if args.backup_to is not None:
            count, checksum = backup_local_profile(args.root, args.backup_to)
        else:
            count, checksum = fingerprint_local_profile(
                args.root, verify_permissions=args.verify_restore, source_root=args.source_root,
            )
    except FileExistsError:
        print("Choose a new backup destination. Existing files will not be overwritten.", file=sys.stderr)
        return 1
    except (OSError, UnicodeError):
        if args.backup_to is not None:
            print("Backup failed. Check the source, destination permissions and free space.", file=sys.stderr)
            return 1
        print("The local profile is missing, unreadable, or contains an unsafe path.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    if expected is not None and expected.lower() != checksum:
        print("The local profile does not match the recorded fingerprint.", file=sys.stderr)
        return 1
    if args.verify_positions:
        try:
            versions, histories = _verify_positions(args.root)
            if fingerprint_local_profile(args.root, verify_permissions=True,
                                         source_root=args.source_root) != (count, checksum):
                raise ValueError("Profile changed during position check")
        except (OSError, ValueError, RecursionError):
            print("Position recovery could not be verified. Check the saved versions, current tracked list, "
                  "Monitor history, benchmarks, KPI choices, operating measures, earnings dates, expectations, "
                  "guidance, valuation assumptions, review progress, research priorities, portfolio tests and "
                  "private permissions on a stable copy.",
                  file=sys.stderr)
            return 1
        print(f"Position history verified · {versions} saved versions · latest sheet matches the tracked list.")
        if histories:
            label = "history" if histories == 1 else "histories"
            print(f"Verified {histories} benchmark {label}. Price freshness was not assessed.")
    print(f"{count} files | SHA-256 {checksum}")
    if args.source_root is not None or args.backup_to is not None:
        print("Separate copy verified. Encryption and physical storage were not checked.")
    if args.verify_restore:
        print("Restored content, ownership, and permissions verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
