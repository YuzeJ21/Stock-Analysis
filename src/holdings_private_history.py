"""Bounded owner-only histories. Callers hold a shared lock for reads and an exclusive lock for writes."""
from dataclasses import asdict
from hashlib import sha256
import os

from src.company_sec_online_preview import _utc_timestamp
from src.personal_refresh_store import _file_revision
from src.personal_research_list import _json, _publish_private_file
from src.sec_association_receipt import _json_object


_LIMIT = 1024 * 1024
_BAD = "Cannot verify private research history"


def read_history(fd, name, schema, kind, now):
    revision = _file_revision(fd, name, _LIMIT)
    if not revision:
        return (), None
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
            raise ValueError(_BAD)
        raw = stream.read(_LIMIT + 1)
    packet = _json_object(raw, _BAD)
    if (len(raw) != info.st_size or packet.pop("sha256", None) != sha256(_json(packet)).hexdigest()
            or set(packet) != {"schema", "entries"}
            or not isinstance(packet["entries"], list) or not packet["entries"]):
        raise ValueError(_BAD)
    try:
        rows = tuple(kind(**entry) for entry in packet["entries"])
    except (TypeError, AttributeError, OverflowError) as exc:
        raise ValueError(_BAD) from exc
    # Histories with optional fields keep old rows intact and version the file by its contents.
    if packet["schema"] != (schema(rows) if callable(schema) else schema):
        raise ValueError(_BAD)
    times = [_utc_timestamp(row.saved_at) for row in rows]
    if times[-1] > now or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError(_BAD)
    return rows, revision


def publish_history(fd, name, schema, rows):
    packet = dict(schema=schema, entries=[asdict(r) for r in rows])
    raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n"
    if len(raw) > _LIMIT:
        raise ValueError(_BAD)
    _publish_private_file(fd, name, raw)
