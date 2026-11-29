"""Publish one complete CSV generation while its ledger write lock is held."""

from __future__ import annotations

import csv
import os
import stat
import tempfile
from io import StringIO
from pathlib import Path
from typing import Mapping, Sequence

from src.research_ledger_lock import resolve_ledger_path


def _write_complete(handle, raw: bytes) -> None:
    if handle.write(raw) != len(raw):
        raise OSError("Incomplete research ledger write")


def publish_ledger_append(
    path: Path | str, *, fieldnames: Sequence[str], row: Mapping[str, object]
) -> None:
    """Atomically publish validated history plus one row under the caller's lock.

    Existing bytes and file permissions are retained. A failure before replacement
    leaves the published ledger untouched. A directory sync failure can occur
    after publication, so callers must reload before retrying an uncertain save.
    """

    destination = resolve_ledger_path(path)
    info = destination.stat() if destination.exists() else None
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    if info is None or info.st_size == 0:
        writer.writeheader()
    writer.writerow(row)
    appended = output.getvalue().encode("utf-8")

    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
    pending = None
    try:
        descriptor, name = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
        )
        pending = Path(name)
        try:
            handle = os.fdopen(descriptor, "wb")
        except BaseException:
            os.close(descriptor)
            raise
        with handle:
            last_byte = b""
            if info is not None:
                # Retain the existing append API's filesystem write permission
                # check even though publication replaces the file atomically.
                with destination.open("r+b") as source:
                    while chunk := source.read(1024 * 1024):
                        _write_complete(handle, chunk)
                        last_byte = chunk[-1:]
            if last_byte not in (b"", b"\r", b"\n"):
                _write_complete(handle, b"\r\n")
            _write_complete(handle, appended)
            handle.flush()
            if info is not None:
                os.fchmod(handle.fileno(), stat.S_IMODE(info.st_mode))
            os.fsync(handle.fileno())
        os.replace(pending, destination)
        os.fsync(directory_fd)
    finally:
        try:
            if pending is not None:
                pending.unlink(missing_ok=True)
        finally:
            os.close(directory_fd)
