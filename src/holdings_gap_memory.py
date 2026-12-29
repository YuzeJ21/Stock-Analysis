"""Owner interpretations tied to one reviewed link and its fixed two-fund window."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import re

from src import holdings_benchmarks as funds, holdings_hypothesis_store as links
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_gap_followup import review, _BEFORE, _AFTER
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.holdings_sessions import close_time, trailing_sessions
from src.personal_refresh_store import _read_cache, monitor_cache_revision
from src.personal_research_list import _json, _list_directory, _read_list

_FILE = "local.joint-gap-reviews.json"
_SCHEMA = "joint-gap-reviews-v1"
_BAD = "Cannot verify private joint gap reviews"


def _now():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Note:
    hypothesis: str
    left: str
    right: str
    end: str
    before: int
    after: int
    digest: str
    interpretation: str
    saved_at: str

    def __post_init__(self):
        link, saved = _utc_timestamp(self.hypothesis), _utc_timestamp(self.saved_at)
        end = _iso_date(self.end)
        days = trailing_sessions(end, 12)
        if (not link or not saved or not days or close_time(end) > saved
                or not close_time(_iso_date(days[5])) <= link < close_time(_iso_date(days[6]))
                or not all(isinstance(x, str) for x in (self.left, self.right, self.digest))
                or not self.left < self.right or not re.fullmatch("[0-9a-f]{64}", self.digest)
                or any(type(x) is not int or not 0 <= x <= 5 for x in (self.before, self.after))
                or not links._text(self.interpretation)):
            raise ValueError(_BAD)

    @property
    def key(self):
        return self.hypothesis, self.left, self.right


def fingerprint(group, sample, names):
    if set(sample.fits) != {"SPY", "QQQ"} or len(names) != 2 or tuple(sorted(set(names))) != names:
        raise ValueError(_BAD)
    joint = sample.joint(names, ("SPY", "QQQ"))
    counts = tuple(sum(i in joint for i in period) for period in (_BEFORE, _AFTER))
    key = sha256(_json((asdict(group), asdict(sample), names))).hexdigest()
    return sample.dates[-1], *counts, key


def _validate(rows, groups):
    members = {g.saved_at: {link.ticker for link in g.links} for g in groups}
    latest = {}
    for note in rows:
        if (not {note.left, note.right} <= members.get(note.hypothesis, set())
                or latest.get(note.key) == note.digest):
            raise ValueError(_BAD)
        latest[note.key] = note.digest


def _read(fd, groups):
    rows, revision = read_history(fd, _FILE, _SCHEMA, Note, _now())
    _validate(rows, groups)
    return rows, revision


def history(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, links._read(fd)[0])


def _recheck(fd, tracked, profile, group, now, cache):
    from src.personal_filing_check import latest_refresh_status

    if not cache or cache != monitor_cache_revision(fd, "local"):
        raise ValueError(_BAD)
    rows = _read_cache(fd, "local", tracked, cache)
    checks = latest_refresh_status({"personal-sec-filings:local": (None, rows)}, "local")
    benchmarks = funds._series(funds._selected_locked(fd, now.date())[0])
    result = analyze_holdings(profile.positions, checks, today=now.date(), benchmarks=benchmarks,
                              positions_as_of=profile.as_of)
    sample, issue = review(group, result, checks, benchmarks, now)
    if issue or not sample:
        raise ValueError(_BAD)
    return sample


def save(root, sheet, revision, cache, group, names, displayed, text):
    """Recompute both fits from the same locked, verified profile and monitor inputs."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        tracked = _read_list(fd, "local")
        profile = _profile(fd, tracked)
        groups, _ = links._read(fd)
        rows, current = _read(fd, groups)
        now = _now()
        if (profile.revision != sheet or not profile.confirmed or profile.unmatched or revision != current
                or next((g for g in reversed(groups) if g.group == group.group), None) != group
                or rows and _utc_timestamp(rows[-1].saved_at) >= now):
            raise ValueError(_BAD)
        fresh = _recheck(fd, tracked, profile, group, now, cache)
        facts = fingerprint(group, fresh, names)
        if facts != displayed:
            raise ValueError(_BAD)
        item = Note(group.saved_at, *names, *facts, text, now.isoformat())
        updated = (*rows, item)
        _validate(updated, groups)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd, groups)[0] != updated:
            raise ValueError(_BAD)


def _show(st, note, label):
    st.text(f"{label} · {note.left} / {note.right} · Saved {note.saved_at}\n"
            f"Both funds · {note.before} of 5 before → {note.after} of 5 after · Through {note.end}\n"
            f"{note.interpretation}", width="stretch")


def recall(st, root, group, scope, watchlist, now):
    if not st.checkbox("Recall my five-session interpretations", key=_scope(scope, group, "recall")):
        return
    try:
        rows, _ = history(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Could not verify earlier price observations.")
        return
    previous = [r for r in rows if r.hypothesis == group.saved_at]
    if not previous:
        st.caption("No saved interpretation for this link version.")
        return
    for note in reversed(previous):
        _show(st, note, "Historical interpretation")
    st.caption("These were your observations at saving. Prices are not rechecked here. Use Stress test to "
               "compare against retained closes. A count of joint shortfalls cannot establish a business cause.")
    if watchlist:
        from src.holdings_gap_evidence import render
        render(st, group, previous, watchlist, now, scope, root=root)


def interpret(st, root, profile, group, names, sample):
    from src.holdings_hypothesis_ui import _monitor_revision

    if set(sample.fits) != {"SPY", "QQQ"}:
        return
    try:
        rows, revision = history(root)
        displayed = fingerprint(group, sample, names)
    except (ValueError, OSError, RecursionError):
        st.warning("Could not verify private interpretations. The price comparison remains available.")
        return
    previous = next((r for r in reversed(rows) if r.key == (group.saved_at, *names)), None)
    if previous:
        if previous.digest == displayed[-1]:
            _show(st, previous, "Checked against retained evidence")
            return
        _show(st, previous, "Previous interpretation · evidence changed")
    cache = _monitor_revision(st)
    token = _scope("pair-review", profile.revision, revision, cache, group, names, displayed)
    if not st.checkbox("Keep my interpretation of this pair", key=token+"-keep"):
        return
    st.caption(f"Joint misses under both funds · {displayed[1]} of 5 before and {displayed[2]} of 5 after. "
               "Only the pair, dates, counts, evidence fingerprint and your note are saved privately. "
               "The app does not copy prices, quantities or returns into the note.")
    text = st.text_input("What would I check about this pattern next?", max_chars=240, key=token+"-note").strip()
    if not links._text(text):
        return
    if st.button("Save my five-session interpretation", key=_scope(token, text)):
        try:
            save(root, profile.revision, revision, cache, group, names, displayed, text)
        except (ValueError, OSError, RecursionError, KeyError, TypeError, ArithmeticError):
            st.warning("Could not reproduce this comparison. Recheck Monitor, both benchmarks and the saved link.")
            return
        st.rerun()
