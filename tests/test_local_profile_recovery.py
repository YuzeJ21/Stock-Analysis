from pathlib import Path
import os
import shutil
import subprocess
import sys

import pytest

from src.local_profile_recovery import fingerprint_local_profile, main


# The previous runbook's checksum for this fixture, including directory order.
LEGACY_SHA256 = "4d50e572a6ea95926cebe566c608be7e8f23f76ec473b01a3e55402c9328b689"


@pytest.fixture
def source_profile(tmp_path):
    root = tmp_path / "source"
    for name in ("data/local/a", "outputs/local"):
        (root / name).mkdir(parents=True)
    for name, data in (("data/local/a/rows.csv", b"one\n"), ("data/local/a.txt", b"two\n"),
                       ("outputs/local/notes.json", b"{}\n")):
        (root / name).write_bytes(data)
    for base in (root / "data/local", root / "outputs/local"):
        for entry in (base, *base.rglob("*")):
            entry.chmod(0o700 if entry.is_dir() else 0o600)
    return root


def test_module_matches_runbook_fingerprint_on_private_copy(source_profile, tmp_path):
    restored = shutil.copytree(source_profile, tmp_path / "Restored Research")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "src.local_profile_recovery", "--root", str(restored),
         "--expected-sha256", LEGACY_SHA256, "--verify-restore"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"3 files | SHA-256 {LEGACY_SHA256}", "Restored content, ownership, and permissions verified.",
    ]
    assert fingerprint_local_profile(source_profile) == fingerprint_local_profile(restored)


@pytest.mark.parametrize("name,mode", [("outputs/local/notes.json", 0o644), ("outputs/local", 0o755)])
def test_same_bytes_with_incorrect_restored_permissions_are_held(source_profile, name, mode, capsys):
    (source_profile / name).chmod(mode)
    assert fingerprint_local_profile(source_profile) == (3, LEGACY_SHA256)
    assert main(["--root", str(source_profile), "--expected-sha256", LEGACY_SHA256, "--verify-restore"]) == 1
    result = capsys.readouterr()
    assert not result.out
    assert "owner-only" in result.err
    assert name not in result.err


def test_changed_bytes_fail_the_recorded_comparison(source_profile, capsys):
    (source_profile / "outputs/local/notes.json").write_bytes(b"[]\n")
    assert main(["--root", str(source_profile), "--expected-sha256", LEGACY_SHA256]) == 1
    result = capsys.readouterr()
    assert "does not match" in result.err
    assert not result.out


@pytest.mark.parametrize("entry", ["missing-scope", "file-symlink", "parent-symlink", "fifo", "hardlink"])
def test_restore_check_rejects_incomplete_or_unsafe_entries(source_profile, tmp_path, entry, capsys):
    output = source_profile / "outputs"
    notes = output / "local/notes.json"
    if entry == "missing-scope":
        (output / "local").rename(tmp_path / "missing")
    elif entry == "file-symlink":
        notes.rename(tmp_path / "private-target.json")
        notes.symlink_to(tmp_path / "private-target.json")
    elif entry == "parent-symlink":
        output.rename(tmp_path / "private-parent")
        output.symlink_to(tmp_path / "private-parent", target_is_directory=True)
    elif entry == "fifo":
        os.mkfifo(output / "local/private-pipe")
    else:
        os.link(notes, tmp_path / "private-alias.json")

    assert main(["--root", str(source_profile), "--expected-sha256", LEGACY_SHA256, "--verify-restore"]) == 1
    result = capsys.readouterr()
    assert not result.out
    assert not any(name in result.err for name in (str(source_profile), "private-target", "private-alias", "private-pipe"))


def test_restore_check_requires_the_recorded_fingerprint(source_profile):
    with pytest.raises(SystemExit) as failure:
        main(["--root", str(source_profile), "--verify-restore"])
    assert failure.value.code == 2


def test_separate_copy_uses_recorded_contents_even_if_source_has_changed(source_profile, tmp_path, capsys):
    restored = shutil.copytree(source_profile, tmp_path / "Restored Research")
    (source_profile / "outputs/local/notes.json").write_bytes(b"new research")
    args = ["--root", str(restored), "--source-root", str(source_profile), "--expected-sha256", LEGACY_SHA256]
    assert main([*args, "--verify-restore"]) == 0
    result = capsys.readouterr()
    assert f"3 files | SHA-256 {LEGACY_SHA256}" in result.out
    assert "Separate copy" in result.out
    assert "Restored content, ownership, and permissions verified." in result.out
    assert str(tmp_path) not in result.out
    assert not result.err

    (restored / "outputs/local/notes.json").write_bytes(b"new research")
    assert main(args) == 1
    result = capsys.readouterr()
    assert "does not match" in result.err
    assert not result.out


@pytest.mark.parametrize("case", ["same", "alias", "nested", "hard-linked", "missing-source"])
def test_separate_copy_rejects_non_independent_or_missing_locations(source_profile, tmp_path, case, capsys):
    copy = tmp_path / "private-copy"
    if case == "same":
        copy = source_profile
    elif case == "alias":
        copy.symlink_to(source_profile, target_is_directory=True)
    elif case == "nested":
        copy = source_profile / "private-copy"
        for name in ("data", "outputs"):
            shutil.copytree(source_profile / name, copy / name)
    elif case == "hard-linked":
        shutil.copytree(source_profile, copy, copy_function=os.link)
    else:
        copy = source_profile
        source_profile = tmp_path / "missing-source"
    assert main(["--root", str(copy), "--source-root", str(source_profile),
                 "--expected-sha256", LEGACY_SHA256]) == 1
    result = capsys.readouterr()
    assert not result.out
    assert result.err and str(tmp_path) not in result.err and "notes.json" not in result.err


def test_separate_copy_check_requires_recorded_fingerprint(source_profile):
    with pytest.raises(SystemExit) as failure:
        main(["--root", str(source_profile), "--source-root", str(source_profile)])
    assert failure.value.code == 2


def test_parent_symlinks_allow_a_real_copy_but_cannot_disguise_the_source(source_profile, tmp_path, capsys):
    parent_alias = tmp_path / "alias"
    parent_alias.symlink_to(tmp_path, target_is_directory=True)
    shutil.copytree(source_profile, tmp_path / "copy")
    args = ["--source-root", str(source_profile), "--expected-sha256", LEGACY_SHA256]
    assert main([*args, "--root", str(parent_alias / "copy")]) == 0
    assert "Separate copy verified" in capsys.readouterr().out
    assert main([*args, "--root", str(parent_alias / source_profile.name)]) == 1
    assert "separate copy" in capsys.readouterr().err


def test_backup_copies_only_verified_private_roots_without_modifying_source(source_profile, tmp_path, capsys):
    (source_profile / ".env").write_bytes(b"private")
    (source_profile / "data/other.csv").write_bytes(b"other")
    (source_profile / "outputs/local/notes.json").chmod(0o644)
    backup = tmp_path / "Backup 1"
    args = ["--root", str(source_profile), "--backup-to", str(backup)]
    assert main(args) == 0
    result = capsys.readouterr()
    assert LEGACY_SHA256 in result.out and "Encryption and physical storage were not checked" in result.out
    assert "notes.json" not in result.out and str(tmp_path) not in result.out and not result.err
    assert sorted(p.name for p in backup.iterdir()) == ["data", "outputs"]
    assert not (backup / "data/other.csv").exists()
    for path in [backup, *backup.rglob("*")]:
        assert path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600)
    assert fingerprint_local_profile(backup, verify_permissions=True, source_root=source_profile) == (3, LEGACY_SHA256)
    assert (source_profile / "outputs/local/notes.json").stat().st_mode & 0o777 == 0o644
    assert main(args) == 1
    assert fingerprint_local_profile(backup) == (3, LEGACY_SHA256)


@pytest.mark.parametrize("case", ["nested", "alias", "file", "directory", "symlink", "hardlink", "fifo"])
def test_backup_rejects_overwrites_links_and_special_files(source_profile, tmp_path, case, capsys):
    backup = tmp_path / "new"
    sentinel = tmp_path / "existing"
    sentinel.write_bytes(b"untouched")
    if case == "nested":
        backup = source_profile / "bad"
    elif case == "alias":
        backup.symlink_to(sentinel)
    elif case == "file":
        backup = sentinel
    elif case == "directory":
        backup.mkdir()
    elif case == "symlink":
        (source_profile / "outputs/local/private").symlink_to(sentinel)
    elif case == "hardlink":
        os.link(sentinel, source_profile / "outputs/local/private")
    else:
        os.mkfifo(source_profile / "outputs/local/private")
    assert main(["--root", str(source_profile), "--backup-to", str(backup)]) == 1
    result = capsys.readouterr()
    assert result.err and not result.out and str(tmp_path) not in result.err
    assert sentinel.read_bytes() == b"untouched"
    if case == "directory":
        assert not list(backup.iterdir())
    elif case == "alias":
        assert backup.is_symlink()
    elif case != "file":
        assert not backup.exists()


@pytest.mark.parametrize("failure", ["source", "copy", "extra"])
def test_backup_integrity_failure_removes_only_created_entries(source_profile, tmp_path, monkeypatch, failure):
    from src import local_profile_recovery as recovery

    backup = tmp_path / "backup"
    original = recovery.fingerprint_local_profile

    def changed(root, **kwargs):
        if (backup / "outputs/local/notes.json").exists():
            if failure == "extra":
                (backup / "keep").write_bytes(b"unrelated")
                raise OSError("interrupted")
            target = source_profile if failure == "source" else backup
            (target / "outputs/local/notes.json").write_bytes(b"changed")
        return original(root, **kwargs)

    monkeypatch.setattr(recovery, "fingerprint_local_profile", changed)
    assert main(["--root", str(source_profile), "--backup-to", str(backup)]) == 1
    if failure == "extra":
        assert list(backup.iterdir()) == [backup / "keep"]
        assert (backup / "keep").read_bytes() == b"unrelated"
    else:
        assert not backup.exists()


def test_backup_rejects_a_link_in_the_destination_path(source_profile, tmp_path):
    (tmp_path / "disk").mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    assert main(["--root", str(source_profile), "--backup-to", str(alias / "disk/copy")]) == 1
    assert not (tmp_path / "disk/copy").exists()


def test_backup_write_failure_rolls_back_without_exposing_paths(source_profile, tmp_path, monkeypatch, capsys):
    def fail(_source, target):
        target.write(b"partial")
        raise OSError("private failure details")

    monkeypatch.setattr(shutil, "copyfileobj", fail)
    backup = tmp_path / "backup"
    assert main(["--root", str(source_profile), "--backup-to", str(backup)]) == 1
    assert not backup.exists() and fingerprint_local_profile(source_profile) == (3, LEGACY_SHA256)
    assert "private failure details" not in capsys.readouterr().err


def test_backup_is_explicit_and_separate_from_verification(source_profile, tmp_path):
    backup = tmp_path / "backup"
    for args in (["--backup-to", str(backup), "--expected-sha256", LEGACY_SHA256], ["--b", str(backup)]):
        with pytest.raises(SystemExit):
            main(["--root", str(source_profile), *args])
    assert not backup.exists()


@pytest.mark.parametrize("damage", [None, "kpis", "reviews", "expectations", "earnings dates", "hurdles", "guidance"])
def test_restore_checks_optional_portfolio_files_even_with_matching_fingerprint(tmp_path, capsys, damage, monkeypatch):
    from datetime import datetime, timezone
    from src import holdings_events as events
    from src import holdings_expectations as forecasts, holdings_kpi_review as kpis, holdings_review_inbox as inbox
    from src import holdings_hurdle_store as hurdles
    from src import holdings_guidance as guidance
    from src.local_profile_recovery import backup_local_profile
    from test_holdings_profile import _load, _path
    from test_holdings_recovery import _args, _build

    source = tmp_path / "source"
    copy = tmp_path.resolve() / "restored"
    tracked = _build(source)
    profile = _load(source, tracked)
    identity = profile.positions[0].identity
    kpis._save(source, (identity,), {identity: "operating_income"}, None)
    monkeypatch.setattr(forecasts, "_now", lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
    monkeypatch.setattr(events, "_now", forecasts._now)
    announcement = events.Announcement(*identity, "2026-11-30", "2026-12-21", "Before open", "2026-12-02",
                                       "https://issuer.example/results", events._now().isoformat())
    events._save(source, profile.revision, None, identity, announcement)
    forecasts._save(source, (identity,), None, identity, "2027-01-01", "2027-03-31", "Revenues", "883.43")
    item, = inbox._edits(profile)
    inbox._save(source, tracked, profile, None, None, item, "Deferred")
    if damage:
        files = {"kpis": kpis._FILE, "reviews": inbox._FILE, "expectations": forecasts._FILE,
                 "earnings dates": events._FILE, "hurdles": hurdles._FILE, "guidance": guidance._FILE}
        path = _path(source).with_name(files[damage])
        path.write_bytes(b"unreadable private content")

    count, digest = backup_local_profile(source, copy)
    result = main([*_args(copy, digest), "--source-root", str(source)])
    out, err = capsys.readouterr()
    if damage:
        assert result == 1 and "Position recovery could not be verified" in err and not out
    else:
        assert result == 0 and "2 saved versions" in out and not err
    private = (*identity, "operating_income", item.identity, "Deferred", "unreadable private content",
               "883.43", "2027-03-31", announcement.source, announcement.report, str(tmp_path))
    assert all(value not in out + err for value in private)
    assert fingerprint_local_profile(copy) == (count, digest) == fingerprint_local_profile(source)
