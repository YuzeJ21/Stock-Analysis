"""Private research criteria, independent of the current tickers or hypothetical position sizes."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import fcntl
import re

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.holdings_research_priority import METRICS, gap
from src.personal_research_list import _list_directory, _read_list

_FILE = "local.candidate-criteria.json"
_SCHEMA = "candidate-criteria-v1"
_BAD = "Cannot verify research criteria"


def _now():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Criteria:
    minimums: tuple
    cap: str
    saved_at: str

    def __post_init__(self):
        if (not _utc_timestamp(self.saved_at) or type(self.minimums) is not tuple
                or len(self.minimums) != len(METRICS) or not any(self.minimums)
                or any(not isinstance(s, str) or s and not re.fullmatch(r"-?[0-9]{1,6}(?:\.[0-9]{1,2})?", s)
                       for s in (*self.minimums, self.cap))
                or self.cap and not 0 <= Decimal(self.cap) <= 100):
            raise ValueError(_BAD)

    def compare(self, pair):
        return {metric: (gap(pair, metric) if pair else None, Decimal(value))
                for metric, value in zip(METRICS, self.minimums, strict=True) if value}


def _decode(minimums, cap, saved_at):
    if not isinstance(minimums, list):
        raise ValueError(_BAD)
    return Criteria(tuple(minimums), cap, saved_at)


def _read(fd):
    return read_history(fd, _FILE, _SCHEMA, _decode, _now())


def history(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def latest(root):
    rows, revision = history(root)
    return (rows[-1] if rows else None), revision


def save(root, sheet, revision, limits, cap):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        history, actual = _read(fd)
        now = _now()
        item = Criteria(limits, cap, now.isoformat())
        if (actual != revision or profile.revision != sheet or not profile.confirmed or profile.unmatched
                or history and (_utc_timestamp(history[-1].saved_at) >= now
                                or (history[-1].minimums, history[-1].cap) == (limits, cap))):
            raise ValueError(_BAD)
        updated = (*history, item)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[0] != updated:
            raise ValueError(_BAD)


def dependency(values, members, holding, share, cap):
    """Move a fraction of one holding to an unheld business. Leave the rest of the basket untouched."""
    if not members or not set(members) <= values.keys() or not 0 < share <= 100 or not 0 <= cap <= 100:
        raise ValueError(_BAD)
    with localcontext() as ctx:
        ctx.prec = 128
        total = sum(values.values())
        present = sum(values[k] for k in set(members))
        amount = values[holding] * share / 100
        low = present - (amount if holding in members else 0)
        high = low + amount
        verdict = ("Over either way" if low * 100 > total * cap else
                   "Depends on link" if high * 100 > total * cap else "Within either way")
        return tuple(v * 100 / total for v in (amount, present, low, high)), verdict
