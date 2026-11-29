"""Normal research append engines publish complete, durable CSV generations."""

import json
import os
import resource
import select
import signal
import stat
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from src.catalyst_evidence_timeline import (
    CatalystEvent, append_reviewed_event, load_catalyst_events,
)
from src.company_research_notes import CompanyNotesScope, load_company_notes, notes_paths
from src.research_record_authoring import (
    build_authoring_draft, confirm_authoring_preview, preview_authoring_record,
)
from src.research_outcome_review import (
    ResearchOutcome, append_reviewed_outcome, load_outcomes,
)
from src.research_thesis_journal import (
    JournalEntry, append_journal_entry, load_journal_entries,
)


KINDS = ("thesis", "evidence", "catalyst", "outcome")
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _engine(kind):
    thesis = JournalEntry(
        "research-thesis-journal-v1", "entry-first", "demo", "FICT", "thesis-one",
        "thesis", "2026-11-07T12:00:00Z", "2026-11-07T11:00:00Z", "reviewer",
        'Original café, "quoted"\ncompany thesis.', "", "", "", "", "0.50",
        "2026-12-01", "",
    )
    if kind == "thesis":
        revision = replace(thesis, entry_id="entry-second", summary="Revised company thesis.",
                           supersedes_entry_id=thesis.entry_id)
        return append_journal_entry, load_journal_entries, thesis, revision, {}
    if kind == "evidence":
        evidence = replace(thesis, entry_id="entry-second", entry_type="evidence",
                           summary="A supporting company observation.", evidence_direction="supporting",
                           source="company_ir", source_ref="https://example.invalid/evidence",
                           source_published_at="2026-11-07T10:00:00Z", confidence="", review_due_date="")
        return append_journal_entry, load_journal_entries, thesis, evidence, {}
    if kind == "catalyst":
        first = CatalystEvent(
            "catalyst-evidence-v1", "event-first", "demo", "FICT", "earnings", "Results",
            "2026-12-01T12:00:00Z", "2026-11-07T10:00:00Z", "2026-11-07T11:00:00Z",
            "company_ir", "https://example.invalid/first", "candidate_context_only", "reviewer",
            'Original café, "quoted"\ncompany catalyst.',
        )
        second = replace(first, event_id="event-second", source_ref="https://example.invalid/second",
                         summary="A second company catalyst.")
        return append_reviewed_event, load_catalyst_events, first, second, {"confirm_reviewed": True}
    first = ResearchOutcome(
        "research-outcome-review-v1", "outcome-first", "demo", "FICT", "thesis-one", "entry-first",
        "2026-11-07T12:00:00Z", "2026-11-01T12:00:00Z", "2026-11-07T11:00:00Z", "reviewer",
        "mixed", 'Original café, "quoted"\ncompany outcome.', "reviewed_research_record",
        "journal://first", "2026-11-07T10:00:00Z", "Record the learning.",
    )
    second = replace(first, outcome_id="outcome-second", source_ref="journal://second",
                     summary="A second company outcome.")
    return append_reviewed_outcome, load_outcomes, first, second, {"confirm_reviewed": True}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("existing", (False, True))
def test_real_short_write_preserves_the_published_ledger(tmp_path, kind, existing):
    append, load, first, second, kwargs = _engine(kind)
    target = tmp_path / "ledger.csv"
    if existing:
        append(target, first, **kwargs)
    original = target.read_bytes() if existing else None
    row = replace(second if existing else first, summary="x" * 20000)
    old_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    old_signal = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, ((len(original) if original else 0) + 200, old_limit[1]))
    try:
        with pytest.raises(OSError):
            append(target, row, **kwargs)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, old_limit)
        signal.signal(signal.SIGXFSZ, old_signal)
    if existing:
        assert target.read_bytes() == original
        assert load(target) == (first,)
    else:
        assert not target.exists()
    assert tuple(tmp_path.iterdir()) == ((target,) if existing else ())


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("existing", (False, True))
def test_encoding_failure_preserves_the_published_ledger(tmp_path, kind, existing):
    append, load, first, second, kwargs = _engine(kind)
    target = tmp_path / "ledger.csv"
    if existing:
        append(target, first, **kwargs)
    original = target.read_bytes() if existing else None
    with pytest.raises(UnicodeError):
        append(target, replace(second if existing else first, summary="invalid \ud800"), **kwargs)
    if existing:
        assert target.read_bytes() == original
        assert load(target) == (first,)
    else:
        assert not target.exists()
    assert tuple(tmp_path.iterdir()) == ((target,) if existing else ())


@pytest.mark.parametrize("kind", KINDS)
def test_success_retains_exact_history_and_existing_permissions(tmp_path, kind):
    append, load, first, second, kwargs = _engine(kind)
    target = tmp_path / "ledger.csv"
    append(target, first, **kwargs)
    target.chmod(0o640)
    original = target.read_bytes()
    append(target, second, **kwargs)
    assert target.read_bytes().startswith(original)
    assert load(target) == (first, second)
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert tuple(tmp_path.iterdir()) == (target,)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("header_only", (False, True))
def test_legacy_csv_without_final_terminator_keeps_a_record_separator(tmp_path, kind, header_only):
    append, load, first, second, kwargs = _engine(kind)
    target = tmp_path / "ledger.csv"
    append(target, first, **kwargs)
    original = target.read_bytes()
    original = original.split(b"\r\n", 1)[0] if header_only else original.removesuffix(b"\r\n")
    target.write_bytes(original)
    assert load(target) == (() if header_only else (first,))
    append(target, first if header_only else second, **kwargs)
    assert target.read_bytes().startswith(original + b"\r\n")
    assert load(target) == ((first,) if header_only else (first, second))


@pytest.mark.parametrize("kind", KINDS)
def test_first_publication_is_owner_private(tmp_path, kind):
    append, load, first, _second, kwargs = _engine(kind)
    target = tmp_path / "ledger.csv"
    previous_mask = os.umask(0)
    try:
        append(target, first, **kwargs)
    finally:
        os.umask(previous_mask)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert load(target) == (first,)


@pytest.mark.parametrize("kind", KINDS)
def test_existing_symlink_alias_updates_the_same_canonical_ledger(tmp_path, kind):
    append, load, first, second, kwargs = _engine(kind)
    target = tmp_path / "ledger.csv"
    alias = tmp_path / "alias.csv"
    append(target, first, **kwargs)
    alias.symlink_to(target)
    original = target.read_bytes()
    assert append(alias, second, **kwargs) == alias
    assert alias.is_symlink()
    assert target.read_bytes().startswith(original)
    assert load(target) == load(alias) == (first, second)


def _draft(kind, row):
    fields = asdict(row)
    for key in ("schema_version", "entry_id", "event_id", "outcome_id", "profile_key",
                "ticker", "entry_type", "recorded_at"):
        fields.pop(key, None)
    return build_authoring_draft(kind, profile_key="demo", ticker="FICT", fields=fields)


def _confirm(preview, draft, paths):
    return confirm_authoring_preview(
        preview, current_draft=draft, paths=paths, active_profile_key="demo",
        active_ticker="FICT", active_kind=draft.record_kind, confirm_reviewed=True,
    )


@pytest.mark.parametrize("kind,existing", (
    ("thesis", False), ("thesis", True), ("evidence", True),
    ("catalyst", False), ("catalyst", True), ("outcome", False), ("outcome", True),
))
def test_company_note_interrupted_confirmation_can_retry_the_same_preview(tmp_path, kind, existing):
    scope = CompanyNotesScope("demo", "FICT", "0000000001")
    paths = notes_paths(scope, project_root=tmp_path)
    append, load, first, second, kwargs = _engine(kind)
    destination = paths.journal if kind in {"thesis", "evidence"} else getattr(paths, kind + "s")
    if kind == "outcome":
        append_journal_entry(paths.journal, _engine("thesis")[2])
    if existing:
        append(destination, first, **kwargs)
    before = destination.read_bytes() if existing else None
    before_notes = load_company_notes(scope, project_root=tmp_path)
    draft = _draft(kind, replace(second if existing else first, summary="x" * 20000))
    preview = preview_authoring_record(
        draft, paths=paths, previewed_at="2026-11-07T12:00:00Z", generated_id="record-retry",
    )
    assert preview.state == "reviewable"
    old_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    old_signal = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, ((len(before) if before else 0) + 200, old_limit[1]))
    try:
        failed = _confirm(preview, draft, paths)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, old_limit)
        signal.signal(signal.SIGXFSZ, old_signal)
    assert failed.state == "save_failed" and not failed.write_performed
    if existing:
        assert destination.read_bytes() == before
    else:
        assert not destination.exists()
    assert load_company_notes(scope, project_root=tmp_path) == before_notes
    saved = _confirm(preview, draft, paths)
    assert saved.state == "saved" and saved.write_performed
    assert load_company_notes(scope, project_root=tmp_path).record_count == before_notes.record_count + 1
    assert len(load(destination)) == (2 if existing else 1)
    if existing:
        assert destination.read_bytes().startswith(before)
    assert _confirm(preview, draft, paths).state == "preview_stale"


@pytest.mark.skipif(os.geteuid() == 0, reason="Root can append to read-only files")
@pytest.mark.parametrize("kind", KINDS)
def test_read_only_ledger_keeps_its_append_denial(tmp_path, kind):
    append, load, first, second, kwargs = _engine(kind)
    target = tmp_path / "ledger.csv"
    append(target, first, **kwargs)
    target.chmod(0o400)
    original = target.read_bytes()
    with pytest.raises(PermissionError):
        append(target, second, **kwargs)
    assert target.read_bytes() == original
    assert load(target) == (first,)
    assert stat.S_IMODE(target.stat().st_mode) == 0o400
    assert tuple(tmp_path.iterdir()) == (target,)


@pytest.mark.parametrize("failure", ("short_write", "write_error", "file_sync", "replace"))
@pytest.mark.parametrize("existing", (False, True))
def test_prepublication_failures_preserve_history_and_clean_pending_files(
    tmp_path, monkeypatch, failure, existing
):
    from src import research_ledger_publication as publication

    append, load, first, second, kwargs = _engine("thesis")
    target = tmp_path / "ledger.csv"
    if existing:
        append(target, first, **kwargs)
    original = target.read_bytes() if existing else None
    original_fdopen = publication.os.fdopen

    class FailingWriter:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def write(self, raw):
            partial = raw[:len(raw) // 2]
            self.handle.write(partial)
            if failure == "write_error":
                raise OSError("injected disk full")
            return len(partial)

    if failure in {"short_write", "write_error"}:
        monkeypatch.setattr(publication.os, "fdopen", lambda *args, **kwargs:
                            FailingWriter(original_fdopen(*args, **kwargs)))
    elif failure == "file_sync":
        monkeypatch.setattr(publication.os, "fsync", lambda _fd:
                            (_ for _ in ()).throw(OSError("injected file sync failure")))
    else:
        monkeypatch.setattr(publication.os, "replace", lambda *_args:
                            (_ for _ in ()).throw(OSError("injected replacement failure")))
    with pytest.raises(OSError):
        append(target, second if existing else first, **kwargs)
    if existing:
        assert target.read_bytes() == original
        assert load(target) == (first,)
    else:
        assert not target.exists()
    assert tuple(tmp_path.iterdir()) == ((target,) if existing else ())


@pytest.mark.parametrize("existing", (False, True))
def test_stream_open_failure_closes_the_pending_descriptor(tmp_path, monkeypatch, existing):
    from src import research_ledger_publication as publication

    append, load, first, second, kwargs = _engine("thesis")
    target = tmp_path / "ledger.csv"
    if existing:
        append(target, first, **kwargs)
    original = target.read_bytes() if existing else None
    original_mkstemp = publication.tempfile.mkstemp
    descriptors = []

    def record_pending_descriptor(*args, **kwargs):
        descriptor, name = original_mkstemp(*args, **kwargs)
        descriptors.append(descriptor)
        return descriptor, name

    def fail_fdopen(*_args, **_kwargs):
        raise OSError("injected stream open failure")

    monkeypatch.setattr(publication.tempfile, "mkstemp", record_pending_descriptor)
    monkeypatch.setattr(publication.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="stream open failure"):
        append(target, second if existing else first, **kwargs)
    assert len(descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(descriptors[0])
    if existing:
        assert target.read_bytes() == original
        assert load(target) == (first,)
    else:
        assert not target.exists()
    assert tuple(tmp_path.iterdir()) == ((target,) if existing else ())


def test_complete_pending_contents_are_synced_before_replace_then_parent_sync(tmp_path, monkeypatch):
    from src import research_ledger_publication as publication

    append, load, first, second, kwargs = _engine("thesis")
    target = tmp_path / "ledger.csv"
    append(target, first, **kwargs)
    target.chmod(0o640)
    original = target.read_bytes()
    original_sync, original_replace = publication.os.fsync, publication.os.replace
    calls = []

    def sync(fd):
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            calls.append("directory_sync")
            assert load(target) == (first, second)
        else:
            calls.append("file_sync")
            assert target.read_bytes() == original
            pending = next(tmp_path.glob(".ledger.csv.*.tmp"))
            assert load(pending) == (first, second)
            assert stat.S_IMODE(info.st_mode) == 0o640
        return original_sync(fd)

    def replace_file(pending, destination):
        assert calls == ["file_sync"]
        calls.append("replace")
        return original_replace(pending, destination)

    monkeypatch.setattr(publication.os, "fsync", sync)
    monkeypatch.setattr(publication.os, "replace", replace_file)
    append(target, second, **kwargs)
    assert calls == ["file_sync", "replace", "directory_sync"]


def test_parent_sync_failure_uses_existing_confirmation_reload_state(tmp_path, monkeypatch):
    from src import research_ledger_publication as publication

    scope = CompanyNotesScope("demo", "FICT", "0000000001")
    paths = notes_paths(scope, project_root=tmp_path)
    draft = _draft("thesis", _engine("thesis")[2])
    preview = preview_authoring_record(
        draft, paths=paths, previewed_at="2026-11-07T12:00:00Z", generated_id="entry-uncertain",
    )
    original_sync = publication.os.fsync

    def fail_directory_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("injected directory sync failure")
        return original_sync(fd)

    monkeypatch.setattr(publication.os, "fsync", fail_directory_sync)
    result = _confirm(preview, draft, paths)
    assert result.state == "save_pending_reload" and not result.write_performed
    assert result.record_id == "entry-uncertain"
    loaded = load_company_notes(scope, project_root=tmp_path)
    assert tuple(row.entry_id for row in loaded.journal) == ("entry-uncertain",)
    assert _confirm(preview, draft, paths).state == "preview_stale"
    assert tuple(paths.journal.parent.iterdir()) == (paths.journal,)


_APPEND_PROCESS = """
import json
import sys
from pathlib import Path
from src import research_ledger_publication as publication
from src.research_thesis_journal import JournalEntry, append_journal_entry

target = Path(sys.argv[1])
row = JournalEntry(**json.loads(sys.argv[2]))
if sys.argv[3] == 'pause':
    original_replace = publication.os.replace
    def pause_before_replace(*args):
        print('pending-ready', flush=True)
        sys.stdin.buffer.read(1)
        return original_replace(*args)
    publication.os.replace = pause_before_replace
else:
    print('append-starting', flush=True)
append_journal_entry(target, row)
print('append-complete', flush=True)
"""


def _append_process(target, row, *, pause=False):
    return subprocess.Popen(
        [sys.executable, "-c", _APPEND_PROCESS, str(target), json.dumps(asdict(row)),
         "pause" if pause else "normal"],
        cwd=PROJECT_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    )


def _read_process_line(process):
    ready, _, _ = select.select([process.stdout], [], [], 10)
    assert ready, "Research append subprocess did not reach its checkpoint"
    return process.stdout.readline().strip()


def _stop_process(process):
    if process.poll() is None:
        process.kill()
    process.communicate(timeout=10)


@pytest.mark.parametrize("existing", (False, True))
def test_killed_writer_cannot_publish_partial_first_or_existing_history(tmp_path, existing):
    append, load, first, second, kwargs = _engine("thesis")
    target = tmp_path / "ledger.csv"
    if existing:
        append(target, first, **kwargs)
    original = target.read_bytes() if existing else None
    row = second if existing else first
    process = _append_process(target, row, pause=True)
    try:
        assert _read_process_line(process) == "pending-ready"
        pending = next(tmp_path.glob(".ledger.csv.*.tmp"))
        assert load(pending) == ((first, second) if existing else (first,))
        process.kill()
        process.communicate(timeout=10)
        assert process.returncode == -signal.SIGKILL
        if existing:
            assert target.read_bytes() == original
            assert load(target) == (first,)
        else:
            assert not target.exists()
        # A killed process can leave a complete private pending file. Normal
        # readers ignore it, and another authorized append can retry safely.
        assert stat.S_IMODE(pending.stat().st_mode) == 0o600
        append(target, row, **kwargs)
        assert load(target) == ((first, second) if existing else (first,))
        if original:
            assert target.read_bytes().startswith(original)
    finally:
        _stop_process(process)


def test_same_namespace_subprocess_appends_serialize_through_a_symlink_alias(tmp_path):
    append, load, first, evidence, kwargs = _engine("evidence")
    target = tmp_path / "ledger.csv"
    alias = tmp_path / "alias.csv"
    append(target, first, **kwargs)
    alias.symlink_to(target)
    original = target.read_bytes()
    row_a = replace(evidence, entry_id="evidence-a", summary="Observation A.")
    row_b = replace(evidence, entry_id="evidence-b", summary="Observation B.")
    process_a = _append_process(target, row_a, pause=True)
    process_b = None
    try:
        assert _read_process_line(process_a) == "pending-ready"
        process_b = _append_process(alias, row_b)
        assert _read_process_line(process_b) == "append-starting"
        ready, _, _ = select.select([process_b.stdout], [], [], 0.2)
        assert not ready and process_b.poll() is None
        assert target.read_bytes() == original
        process_a.stdin.write("\n")
        process_a.stdin.flush()
        output_a, error_a = process_a.communicate(timeout=10)
        output_b, error_b = process_b.communicate(timeout=10)
        assert process_a.returncode == 0, error_a
        assert process_b.returncode == 0, error_b
        assert "append-complete" in output_a and "append-complete" in output_b
        assert target.read_bytes().startswith(original)
        assert load(target) == (first, row_a, row_b)
        assert alias.is_symlink() and load(alias) == load(target)
        assert set(tmp_path.iterdir()) == {target, alias}
    finally:
        _stop_process(process_a)
        if process_b is not None:
            _stop_process(process_b)
