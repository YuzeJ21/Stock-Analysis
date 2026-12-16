"""Owner-entered USD holdings, kept separately from research evidence and prices."""

from dataclasses import asdict, dataclass
from datetime import date
import fcntl
from hashlib import sha256
import os

from src.company_research_notes import valid_notes_cik
from src.online_company_identity import _mode_reason
from src.personal_refresh_store import _file_revision
from src.personal_research_list import (
    MAX_TRACKED_ISSUERS, _json, _list_directory, _publish_private_file, _read_list,
    personal_research_list_enabled,
)
from src.sec_association_receipt import _json_object
from src.sec_research_review import _ticker


_FILE = "local.positions.json"
_SCHEMA = "personal-positions-v1"
_MAX_BYTES = 16 * 1024


def positions_enabled(profile_key):
    return profile_key == "local" and personal_research_list_enabled(profile_key) and not _mode_reason("research")


def _positive(value):
    return type(value) in (int, float) and 1e-20 <= value <= 1e20


@dataclass(frozen=True)
class Position:
    ticker: str
    sec_cik: str
    shares: float
    cost_basis: float | None = None

    def __post_init__(self):
        if not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik):
            raise ValueError("Invalid issuer identity")
        if not _positive(self.shares):
            raise ValueError("Invalid share quantity")
        if self.cost_basis is not None and not (
            _positive(self.cost_basis) or (type(self.cost_basis) in (int, float) and self.cost_basis == 0)
        ):
            raise ValueError("Invalid cost per share")

    @property
    def identity(self):
        return self.ticker, self.sec_cik


@dataclass(frozen=True)
class PositionProfile:
    positions: tuple[Position, ...]
    as_of: str | None
    confirmed: bool
    unmatched: tuple[Position, ...]
    revision: str


def _validate(positions, as_of, confirmed):
    if (type(confirmed) is not bool or not isinstance(as_of, str)
            or date.fromisoformat(as_of).isoformat() != as_of or date.fromisoformat(as_of) > date.today()):
        raise ValueError("Invalid position date or confirmation")
    if (len(positions) > MAX_TRACKED_ISSUERS or any(type(row) is not Position for row in positions)
            or len({row.sec_cik for row in positions}) != len(positions)
            or len({row.ticker.replace(".", "-") for row in positions}) != len(positions)):
        raise ValueError("Invalid or duplicate positions")


def _read(directory, file_revision):
    if file_revision is None:
        return (), None, False
    fd = os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != file_revision:
            raise ValueError("Positions changed during read")
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) != info.st_size:
        raise ValueError("Incomplete position sheet")
    packet = _json_object(raw, "Invalid position sheet")
    digest = packet.pop("sha256", None)
    try:
        if (set(packet) != {"schema", "profile_key", "positions", "as_of", "confirmed"}
                or packet["schema"] != _SCHEMA or packet["profile_key"] != "local"
                or not isinstance(packet["positions"], list) or digest != sha256(_json(packet)).hexdigest()):
            raise ValueError("Invalid position sheet")
        rows = tuple(Position(**item) for item in packet["positions"])
        _validate(rows, packet["as_of"], packet["confirmed"])
    except (TypeError, RecursionError) as exc:
        raise ValueError("Invalid saved position") from exc
    return rows, packet["as_of"], packet["confirmed"]


def _profile(directory, tracked):
    """Caller holds the same lock used to add and remove tracked companies."""
    current = _read_list(directory, "local")
    if (current != tracked or len({issuer.ticker.replace(".", "-") for issuer in current}) != len(current)):
        raise ValueError("Tracked companies changed or have conflicting symbols")
    scope = {(issuer.ticker, issuer.sec_cik) for issuer in current}
    list_id = _file_revision(directory, "local.json", _MAX_BYTES) if directory is not None else None
    file_id = _file_revision(directory, _FILE, _MAX_BYTES) if directory is not None else None
    rows, as_of, confirmed = _read(directory, file_id)
    return PositionProfile(
        tuple(row for row in rows if row.identity in scope), as_of, confirmed,
        tuple(row for row in rows if row.identity not in scope),
        sha256(_json([list_id, file_id])).hexdigest(),
    )


def load_position_profile(profile_key, tracked, *, project_root):
    """Preserve removed or reassigned issuers for explicit reconciliation."""
    if not positions_enabled(profile_key):
        raise ValueError("Positions require Local Research")
    with _list_directory(project_root) as directory:
        if directory is not None:
            fcntl.flock(directory, fcntl.LOCK_SH)
        return _profile(directory, tuple(tracked))


def load_positions(profile_key, tracked, *, project_root):
    profile = load_position_profile(profile_key, tracked, project_root=project_root)
    if profile.unmatched:
        raise ValueError("Review saved positions that no longer match the tracked companies")
    return profile.positions


def save_positions(profile_key, tracked, positions, *, project_root, as_of=None, confirmed=True,
                   revision=None, create_only=False, remove_unmatched=False):
    """Replace the complete local sheet. The editor supplies the revision it displayed."""
    if not positions_enabled(profile_key):
        raise ValueError("Positions require Local Research")
    tracked, positions = tuple(tracked), tuple(positions)
    as_of = date.today().isoformat() if as_of is None else as_of
    _validate(positions, as_of, confirmed)
    with _list_directory(project_root) as directory:
        if directory is None:
            raise ValueError("Track a company before saving positions")
        fcntl.flock(directory, fcntl.LOCK_EX)
        previous = _profile(directory, tracked)
        if ((create_only and previous.as_of is not None)
                or (revision is not None and revision != previous.revision)
                or (previous.unmatched and (remove_unmatched is not True or revision != previous.revision))):
            raise ValueError("Review the latest saved positions before replacing them")
        scope = {(issuer.ticker, issuer.sec_cik) for issuer in tracked}
        if any(row.identity not in scope for row in positions):
            raise ValueError("Position does not match a tracked issuer")
        packet = dict(schema=_SCHEMA, profile_key=profile_key, as_of=as_of,
                      confirmed=confirmed, positions=[asdict(row) for row in positions])
        raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n"
        if len(raw) > _MAX_BYTES:
            raise ValueError("Position sheet too large")
        _publish_private_file(directory, _FILE, raw)
        return _profile(directory, tracked)
