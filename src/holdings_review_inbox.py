"""Remember attention to specific local portfolio events, separately from research decisions."""
import fcntl
import os
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, time, timezone
from hashlib import sha256

from src.holdings_fundamentals import _inventory
from src.holdings_profile import _profile, position_changes, positions_enabled
from src.personal_filing_check import _CURRENT_REPORTS_LIMIT
from src.personal_refresh_store import _file_revision, monitor_cache_revision
from src.personal_research_list import _json, _list_directory, _publish_private_file
from src.sec_association_receipt import _json_object
from src.sec_research_review import _hex


_FILE = "local.portfolio-reviews.json"
_SCHEMA = "holding-review-progress-v1"
_LIMIT = 2 * 1024 * 1024
_STATES = ("Open", "Deferred", "Reviewed")


def _digest(value):
    return sha256(_json(value)).hexdigest()


@dataclass(frozen=True)
class _Item:
    identity: str
    issuer: tuple[str, str]
    day: str
    label: str
    url: str = ""


@dataclass
class InboxCounts:
    filings: int = 0
    edits: int = 0
    deferred: int = 0
    open_ids: tuple[str, ...] = ()


def _pending(items, progress):
    """Share only per-issuer counts with Daily research. Never copy edit or filing text."""
    pending = {}
    for item in items:
        state = progress.get(item.identity, "Open")
        if state == "Reviewed":
            continue
        counts = pending.setdefault(item.issuer, InboxCounts())
        if state == "Deferred":
            counts.deferred += 1
        elif item.url:
            counts.filings += 1
        else:
            counts.edits += 1
        if state == "Open":
            counts.open_ids += (item.identity,)
    return pending


def _edits(profile):
    # Each save is an edit, not a trade. Include the ordinal to distinguish same-day corrections.
    held = {row.identity for row in profile.positions}
    for index, (before, after) in enumerate(zip(profile.history, profile.history[1:]), start=2):
        for change in position_changes(before, after):
            if change.identity not in held or not change.after:
                continue
            prior = vars(change.before) if change.before else None
            identity = _digest(("local", "edit", index, after.as_of, prior, vars(change.after)))
            if change.before is None:
                reason = "Added to sheet"
            elif change.shares_delta:
                reason = f"Shares {change.before.shares} → {change.after.shares}"
                if change.before.cost_basis != change.after.cost_basis:
                    reason += " · Cost basis changed"
            else:
                reason = "Cost basis changed"
            yield _Item(identity, change.identity, after.as_of,
                        f"{change.identity[0]} · {reason} · Save {index} · {after.as_of}")


def _filings(issuer, inventory, updates, check, progress):
    # Use only validated document URLs. A new observation of the same document isn't a new item.
    key = issuer.ticker, issuer.sec_cik
    observed = inventory["observed_at"]
    matched = check.get("filing_status") == "checked" and check.get("filing_success_at") == observed
    recent = set()
    if matched and updates:
        recent.update(item.source_url for item in updates.current_reports if item.observed_at == observed)
    results = {event["anchor"]["accession"] for event in inventory["review_triggers"]
               if event["trigger_type"] == "reported_earnings_filing" and event["anchor"]["form"] in {"8-K", "8-K/A"}}
    reports = inventory["earnings_reports"]
    recent.update(a["source_url"] for a in reports[-_CURRENT_REPORTS_LIMIT:])
    candidates = [anchor for period in inventory["periods"].values() for anchor in period] + reports
    counts = Counter(anchor["accession"] for anchor in candidates + inventory.get("metadata_gaps", []))
    for anchor in candidates:
        if counts[anchor["accession"]] != 1:
            continue
        earnings = anchor["accession"] in results
        identity = _digest(("local", "filing", key, anchor, earnings))
        if (anchor not in inventory["latest"].values() and anchor["source_url"] not in recent
                and identity not in progress):
            continue
        label = f"{issuer.ticker} · {anchor['form']} filed {anchor['filed']} · Observed {observed[:10]}"
        if earnings:
            label += " · Item 2.02"
        yield _Item(identity, key, anchor["filed"], label, anchor["source_url"])


def _progress(directory):
    revision = _file_revision(directory, _FILE, _LIMIT)
    if revision is None:
        return {}, None
    fd = os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
            raise ValueError("Progress changed")
        raw = stream.read(_LIMIT + 1)
    packet = _json_object(raw, "Invalid progress")
    digest = packet.pop("sha256", None)
    progress = packet.get("items")
    if (len(raw) != info.st_size or set(packet) != {"profile_key", "schema", "items"}
            or packet["profile_key"] != "local" or packet["schema"] != _SCHEMA
            or not isinstance(progress, dict)
            or any(not _hex(key) or value not in _STATES for key, value in progress.items())
            or digest != _digest(packet)):
        raise ValueError("Invalid progress")
    return progress, revision


def _save(project_root, tracked, profile, revision, cache, item, action):
    with _list_directory(project_root) as directory:
        if directory is None or not positions_enabled("local"):
            raise ValueError("Local portfolio required")
        fcntl.flock(directory, fcntl.LOCK_EX)
        progress, current = _progress(directory)
        if (current != revision or _profile(directory, tracked).revision != profile.revision
                or monitor_cache_revision(directory, "local") != cache):
            raise ValueError("Portfolio changed")
        if action not in _STATES:
            raise ValueError("Invalid review action")
        # Keep an explicitly reopened item visible even if a newer version has arrived.
        progress[item.identity] = action
        packet = dict(profile_key="local", schema=_SCHEMA, items=progress)
        raw = _json(dict(packet, sha256=_digest(packet))) + b"\n"
        if len(raw) > _LIMIT:
            raise ValueError("Progress file is full")
        _publish_private_file(directory, _FILE, raw)


def render_review_inbox(st, issuers, rows, updates, checks, *, profile, today, profile_key, project_root, inventories):
    if not positions_enabled(profile_key) or profile.unmatched or not profile.positions:
        return
    tracked = tuple(issuer for issuer, _, _ in rows)
    if (any(i not in tracked for i in issuers)
            or tuple((i.ticker, i.sec_cik) for i in issuers) != tuple(p.identity for p in profile.positions)):
        return
    try:
        with _list_directory(project_root) as directory:
            if directory is None:
                return
            fcntl.flock(directory, fcntl.LOCK_SH)
            progress, revision = _progress(directory)
    except (OSError, ValueError):
        st.warning("Private review progress could not be verified. Check your backup before marking items.")
        return

    cutoff = min(datetime.now(timezone.utc), datetime.combine(today, time.max, timezone.utc))
    items = list(_edits(profile))
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        inventory = _inventory(issuer, inventories.get(key), cutoff)
        if inventory:
            items.extend(_filings(issuer, inventory, updates.get(key), checks.get(key, {}), progress))
    if not items:
        return {}
    pending = _pending(items, progress)
    counts = Counter(progress.get(item.identity, "Open") for item in items)
    label = f"Since my last portfolio review · {counts['Open']} open · {counts['Deferred']} deferred"
    with st.expander(label, key="hp-review-inbox", on_change="rerun") as panel:
        if not panel.open:
            return pending
        st.caption(f"Latest annual and quarterly filings, up to {_CURRENT_REPORTS_LIMIT} recent current reports and "
                   "position edits for your holdings. Older filings can appear on first discovery. "
                   "Marking an item changes only private review progress. Evidence gaps and thesis decisions stay unchanged.")
        choices = sorted({item.issuer for item in items})
        focus = None
        if len(choices) > 1:
            choices.insert(0, ())
            if st.session_state.get("hp-inbox-issuer") not in choices:
                st.session_state.pop("hp-inbox-issuer", None)
            focus = st.selectbox("Filter review items by holding", choices, key="hp-inbox-issuer",
                                 format_func=lambda k: k[0] if k else "All holdings")
        if focus:
            items = [item for item in items if item.issuer == focus]
            counts = Counter(progress.get(item.identity, "Open") for item in items)
        states = [state for state in _STATES if counts[state]]
        selected = st.radio("Review status", states, horizontal=True, key="hp-inbox-state",
                            format_func=lambda state: f"{state} ({counts[state]})")
        visible = sorted((i for i in items if progress.get(i.identity, "Open") == selected),
                         key=lambda i: (i.day, i.label), reverse=True)
        cache_entry = st.session_state.get("personal-sec-filings:local")
        cache = cache_entry[2][1] if cache_entry and len(cache_entry) == 3 and cache_entry[2] else None
        key = _digest((str(project_root), revision, profile.revision, cache, focus, selected,
                       [item.identity for item in visible]))
        if len(visible) > 5:
            start = st.selectbox("Review items", list(range(0, len(visible), 5)), key="hp-inbox-page-" + key,
                                 format_func=lambda pos: f"{pos + 1}–{min(pos + 5, len(visible))} of {len(visible)}")
            visible = visible[start:start + 5]
        for item in visible:
            with st.container(horizontal=True, vertical_alignment="center"):
                if item.url:
                    st.link_button(item.label, item.url, key="hp-inbox-source-" + item.identity)
                else:
                    st.text(item.label, width="stretch")
                for state, action in (("Reviewed", "Mark reviewed"), ("Deferred", "Defer"), ("Open", "Reopen")):
                    if state == selected:
                        continue
                    if st.button(action, key=f"hp-item-{key}-{item.identity}-{state}"):
                        try:
                            _save(project_root, tracked, profile, revision, cache, item, state)
                        except (OSError, ValueError):
                            st.warning("Review progress could not be saved. Reopen the latest portfolio before retrying.")
                            return
                        st.rerun()
    return pending
