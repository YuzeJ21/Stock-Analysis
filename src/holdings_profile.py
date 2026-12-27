"""Owner-entered USD holdings, kept separately from research evidence and prices."""

from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, localcontext
import fcntl
from hashlib import sha256
import os

from src.company_research_notes import valid_notes_cik
from src.online_company_identity import _mode_reason
from src.personal_refresh_store import RefreshConflict, _file_revision, monitor_cache_revision
from src.personal_research_list import (
    MAX_TRACKED_ISSUERS, _json, _list_directory, _publish_private_file, _read_list,
    personal_research_list_enabled,
)
from src.sec_association_receipt import _json_object
from src.sec_research_review import _ticker


_FILE = "local.positions.json"
_LEGACY_SCHEMA = "personal-positions-v1"
_SCHEMA = "personal-positions-v2"
_SHEET_BYTES = 16 * 1024
_MAX_BYTES = 4 * 1024 * 1024
_MAX_VERSIONS = 2048


class PositionHistoryFull(ValueError):
    """The next save cannot retain all existing versions within the local limits."""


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
class PositionSnapshot:
    """One complete sheet as saved, including issuers no longer in the tracked list."""
    positions: tuple[Position, ...]
    as_of: str
    confirmed: bool

    def __post_init__(self):
        if not isinstance(self.positions, tuple):
            raise ValueError("Expected an immutable set of positions")
        _validate(self.positions, self.as_of, self.confirmed)


@dataclass(frozen=True)
class PositionChange:
    identity: tuple[str, str]
    before: Position | None
    after: Position | None

    @property
    def shares_delta(self):
        # Decimal avoids subtraction artifacts for fractional shares. The accepted
        # quantity range spans 40 orders of magnitude.
        with localcontext() as context:
            context.prec = 64
            return (Decimal(str(self.after.shares)) if self.after else Decimal(0)) - (
                Decimal(str(self.before.shares)) if self.before else Decimal(0))


def ambiguous_position_ids(identities):
    """Find both sides of a symbol or issuer mismatch between individually valid position sheets."""
    by_symbol, by_issuer, conflicts = {}, {}, set()
    for identity in identities:
        ticker, cik = identity
        for group, key in ((by_symbol, ticker.replace(".", "-")), (by_issuer, cik)):
            prior = group.setdefault(key, identity)
            if prior != identity:
                conflicts.update((prior, identity))
    return conflicts


def position_changes(before: PositionSnapshot, after: PositionSnapshot) -> tuple[PositionChange, ...]:
    """Compare recorded quantities and basis only. A missing row has zero recorded shares."""
    if not isinstance(before, PositionSnapshot) or not isinstance(after, PositionSnapshot) or before.as_of > after.as_of:
        raise ValueError("Select two position sheets in chronological order")
    old = {row.identity: row for row in before.positions}
    new = {row.identity: row for row in after.positions}
    return tuple(PositionChange(key, old.get(key), new.get(key)) for key in old | new
                 if old.get(key) != new.get(key))


def position_windows(history, horizons):
    """Use the final correction on each effective date, never infer a trade or fill an opening gap."""
    effective = {sheet.as_of: sheet for sheet in history}
    windows = {}
    for period, horizon in horizons.items():
        start, end = horizon["start"], horizon["end"]
        if not start or not end:
            continue
        opening = next((effective[day] for day in reversed(effective) if day <= start), None)
        prior = opening
        changes = []
        for day, sheet in effective.items():
            if not start < day <= end:
                continue
            if prior:
                for change in position_changes(prior, sheet):
                    if change.shares_delta:
                        kind = ("Added" if change.before is None else "Removed" if change.after is None
                                else "More shares" if change.shares_delta > 0 else "Fewer shares")
                        changes.append((day, change.identity, kind))
            prior = sheet
        windows[period] = dict(opening=opening, changes=changes)
    return windows


@dataclass(frozen=True)
class PositionProfile:
    positions: tuple[Position, ...]
    as_of: str | None
    confirmed: bool
    unmatched: tuple[Position, ...]
    revision: str
    history: tuple[PositionSnapshot, ...] = ()


def _validate(positions, as_of, confirmed):
    if (type(confirmed) is not bool or not isinstance(as_of, str)
            or date.fromisoformat(as_of).isoformat() != as_of or date.fromisoformat(as_of) > date.today()):
        raise ValueError("Invalid position date or confirmation")
    if (len(positions) > MAX_TRACKED_ISSUERS or any(type(row) is not Position for row in positions)
            or len({row.sec_cik for row in positions}) != len(positions)
            or len({row.ticker.replace(".", "-") for row in positions}) != len(positions)):
        raise ValueError("Invalid or duplicate positions")


def _snapshot(record):
    if (not isinstance(record, dict) or set(record) != {"positions", "as_of", "confirmed"}
            or not isinstance(record["positions"], list) or len(record["positions"]) > MAX_TRACKED_ISSUERS):
        raise ValueError("Invalid position version")
    return PositionSnapshot(tuple(Position(**item) for item in record["positions"]),
                            record["as_of"], record["confirmed"])


def _read(directory, file_revision):
    if file_revision is None:
        return ()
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
        if digest != sha256(_json(packet)).hexdigest() or packet.pop("profile_key", None) != "local":
            raise ValueError("Invalid position sheet")
        schema = packet.pop("schema", None)
        if schema == _LEGACY_SCHEMA and len(raw) <= _SHEET_BYTES:
            return (_snapshot(packet),)
        prior = packet.pop("history", None)
        if schema != _SCHEMA or not isinstance(prior, list) or len(prior) >= _MAX_VERSIONS:
            raise ValueError("Invalid position history")
        history = tuple(_snapshot(item) for item in prior) + (_snapshot(packet),)
        if any(a.as_of > b.as_of for a, b in zip(history, history[1:])):
            raise ValueError("Position versions are out of order")
        return history
    except (TypeError, RecursionError) as exc:
        raise ValueError("Invalid saved position") from exc


def _profile(directory, tracked):
    """Caller holds the same lock used to add and remove tracked companies."""
    current = _read_list(directory, "local")
    if (current != tracked or len({issuer.ticker.replace(".", "-") for issuer in current}) != len(current)):
        raise ValueError("Tracked companies changed or have conflicting symbols")
    scope = {(issuer.ticker, issuer.sec_cik) for issuer in current}
    list_id = _file_revision(directory, "local.json", _SHEET_BYTES) if directory is not None else None
    file_id = _file_revision(directory, _FILE, _MAX_BYTES) if directory is not None else None
    history = _read(directory, file_id)
    latest = history[-1] if history else None
    rows = latest.positions if latest else ()
    return PositionProfile(
        tuple(row for row in rows if row.identity in scope),
        latest.as_of if latest else None, latest.confirmed if latest else False,
        tuple(row for row in rows if row.identity not in scope),
        sha256(_json([list_id, file_id])).hexdigest(), history,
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
                   revision=None, create_only=False, remove_unmatched=False, reviewed_cache=None):
    """Publish the new sheet and all earlier versions in one atomic replacement."""
    if not positions_enabled(profile_key):
        raise ValueError("Positions require Local Research")
    tracked, positions = tuple(tracked), tuple(positions)
    as_of = date.today().isoformat() if as_of is None else as_of
    snapshot = PositionSnapshot(positions, as_of, confirmed)
    with _list_directory(project_root) as directory:
        if directory is None:
            raise ValueError("Track a company before saving positions")
        fcntl.flock(directory, fcntl.LOCK_EX)
        previous = _profile(directory, tracked)
        # The editor checked split disclosures before taking the save lock.
        # A first refresh racing an empty Monitor is also a change.
        if revision is not None and monitor_cache_revision(directory, profile_key) != reviewed_cache:
            raise RefreshConflict("Monitor evidence changed before the position save")
        if ((create_only and previous.as_of is not None)
                or (revision is not None and revision != previous.revision)
                or (previous.unmatched and (remove_unmatched is not True or revision != previous.revision))):
            raise ValueError("Review the latest saved positions before replacing them")
        scope = {(issuer.ticker, issuer.sec_cik) for issuer in tracked}
        if any(row.identity not in scope for row in positions):
            raise ValueError("Position does not match a tracked issuer")
        if previous.as_of and as_of < previous.as_of:
            raise ValueError("Use the latest position date or a later date")
        if previous.history and snapshot == previous.history[-1]:
            return previous
        if len(previous.history) >= _MAX_VERSIONS:
            raise PositionHistoryFull("Position history has reached the version limit")
        packet = dict(schema=_SCHEMA, profile_key=profile_key, **asdict(snapshot),
                      history=[asdict(item) for item in previous.history])
        raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n"
        if len(raw) > _MAX_BYTES:
            raise PositionHistoryFull("Position history exceeds the private file limit")
        _publish_private_file(directory, _FILE, raw)
        return _profile(directory, tracked)
