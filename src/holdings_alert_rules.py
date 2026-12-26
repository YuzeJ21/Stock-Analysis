"""Local alert preferences. Store limits only, never a copy of holdings or readings."""
from decimal import Decimal
import fcntl
from hashlib import sha256
import os
import re

from src.company_research_notes import valid_notes_cik
from src.holdings_profile import _profile, positions_enabled
from src.personal_refresh_store import _file_revision
from src.personal_research_list import _json, _list_directory, _publish_private_file, _read_list
from src.sec_association_receipt import _json_object
from src.sec_research_review import _ticker


_FILE = "local.portfolio-alerts.json"
_SCHEMA = "portfolio-alerts-v1"
_LIMIT = 64 * 1024
_BAD = "Cannot verify private portfolio alerts"
RISK_LABELS = {
    "largest": "Largest weight (%)",
    "top_two": "Top two weights (%)",
    "drawdown": "21-session maximum decline (%)",
    "spy_beta": "63-session beta vs SPY",
    "qqq_beta": "63-session beta vs QQQ",
}


def _valid(value, places, maximum=None):
    return (isinstance(value, str) and re.fullmatch(rf"[0-9]{{1,7}}(?:\.[0-9]{{1,{places}}})?", value)
            and (maximum is None or Decimal(value) <= maximum))


def validate(risk, bands):
    if not isinstance(risk, dict) or risk.keys() - RISK_LABELS.keys() or not isinstance(bands, dict):
        raise ValueError(_BAD)
    for metric, value in risk.items():
        beta = metric.endswith("_beta")
        if not _valid(value, 3 if beta else 2, None if beta else 100):
            raise ValueError(f"Check {RISK_LABELS[metric]}. Enter " + (
                "a nonnegative beta with up to three decimals." if beta else "0 to 100 with up to two decimals."))
    for key, pair in bands.items():
        if (not isinstance(key, tuple) or len(key) != 2 or not _ticker(key[0]) or not valid_notes_cik(key[1])
                or not isinstance(pair, tuple) or len(pair) != 2 or pair == (None, None)):
            raise ValueError(_BAD)
        if any(v is not None and (not _valid(v, 6, 1_000_000) or Decimal(v) <= 0) for v in pair):
            raise ValueError(f"{key[0]} · Enter positive P/E levels up to 1,000,000 with up to six decimals.")
        low, high = pair
        if low and high and Decimal(low) >= Decimal(high):
            raise ValueError(f"{key[0]} · The lower P/E level must be smaller than the upper level.")


def _read(fd):
    revision = _file_revision(fd, _FILE, _LIMIT)
    if revision is None:
        return {}, {}, None
    with os.fdopen(os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
            raise ValueError(_BAD)
        raw = stream.read(_LIMIT + 1)
    data = _json_object(raw, _BAD)
    if (len(raw) != info.st_size or data.pop("sha256", None) != sha256(_json(data)).hexdigest()
            or set(data) != {"schema", "risk", "bands"} or data["schema"] != _SCHEMA
            or not isinstance(data["bands"], list)):
        raise ValueError(_BAD)
    bands = {}
    for row in data["bands"]:
        if not isinstance(row, list) or len(row) != 4 or not _ticker(row[0]) or not valid_notes_cik(row[1]):
            raise ValueError(_BAD)
        key = row[0], row[1]
        if key in bands:
            raise ValueError(_BAD)
        bands[key] = row[2], row[3]
    validate(data["risk"], bands)
    return data["risk"], bands, revision


def load_rules(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return {}, {}, None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def save_rules(root, position_revision, revision, risk, bands, *, remove_inactive=False):
    """Replace active rules only after checking both the edited preferences and position sheet."""
    if not positions_enabled("local") or type(remove_inactive) is not bool:
        raise ValueError(_BAD)
    validate(risk, bands)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        sheet = _profile(fd, _read_list(fd, "local"))
        held = {p.identity for p in sheet.positions}
        _, saved, current = _read(fd)
        if (not held or sheet.unmatched or sheet.revision != position_revision or current != revision
                or bands.keys() - held):
            raise ValueError(_BAD)
        inactive = {} if remove_inactive else {k: v for k, v in saved.items() if k not in held}
        data = dict(schema=_SCHEMA, risk=risk, bands=[[*key, *pair] for key, pair in (inactive | bands).items()])
        raw = _json(dict(data, sha256=sha256(_json(data)).hexdigest())) + b"\n"
        if len(raw) > _LIMIT:
            raise ValueError(_BAD)
        _publish_private_file(fd, _FILE, raw)
