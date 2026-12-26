"""Owner-transcribed quarterly revenue guidance with a separate, dated revision history."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
import fcntl
from hashlib import sha256
import re
from urllib.parse import urlsplit

from src import holdings_review as view
from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import _source, original_period_filing
from src.holdings_expectations import _BASES, _INCOME, _direct_quarter, expectations
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.online_filing_context import validated_filing_inventory
from src.personal_research_list import _list_directory, _read_list
from src.sec_research_review import _ticker
from src.verified_workbench_evidence import _PERIOD_DAYS


_FILE = "local.revenue-guidance.json"
_SCHEMA = "revenue-guidance-v1"
_BAD = "Cannot verify private guidance"
_REVENUE = {k: v for k, v in _BASES.items() if k not in _INCOME}


def _now():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Guidance:
    ticker: str
    sec_cik: str
    start: str
    end: str
    basis: str
    published: str
    low: str
    high: str
    withdrawn: bool
    wording: str
    source: str
    saved_at: str

    def __post_init__(self):
        start, end, published = map(_iso_date, (self.start, self.end, self.published))
        saved = _utc_timestamp(self.saved_at)
        minimum, maximum = _PERIOD_DAYS["quarterly"]
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik) or self.basis not in _REVENUE
                or not start or not end or not published or not saved or published >= end or published > saved.date()
                or not minimum <= (end - start).days <= maximum or type(self.withdrawn) is not bool
                or not isinstance(self.wording, str) or not 1 <= len(self.wording) <= 360
                or self.wording != self.wording.strip() or not self.wording.isprintable()):
            raise ValueError(_BAD)
        if self.withdrawn:
            if (self.low, self.high) != ("", ""):
                raise ValueError(_BAD)
        elif (not all(isinstance(v, str) and re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,2})?", v)
                      for v in (self.low, self.high)) or Decimal(self.low) > Decimal(self.high)):
            raise ValueError(_BAD)
        url = urlsplit(_source(self.source, self))
        if ("?" in self.source or "#" in self.source or url.path in ("", "/")
                or url.hostname.endswith((".local", ".internal", ".localhost"))):
            raise ValueError(_BAD)

    @property
    def identity(self):
        return self.ticker, self.sec_cik

    @property
    def interval(self):
        if self.withdrawn:
            return "Withdrawn"
        lower, upper = Decimal(self.low), Decimal(self.high)
        return view.exact_usd(lower) if lower == upper else f"{view.exact_usd(lower)} to {view.exact_usd(upper)}"


def _validate(rows):
    latest = {}
    for row in rows:
        key = row.identity, row.end
        previous = latest.get(key)
        if previous is None:
            if row.withdrawn:
                raise ValueError(_BAD)
        elif (row.start != previous.start or row.basis != previous.basis or row.published <= previous.published
              or (row.withdrawn and previous.withdrawn)):
            raise ValueError(_BAD)
        latest[key] = row
    return latest


def _read(fd):
    rows, revision = read_history(fd, _FILE, _SCHEMA, Guidance, _now())
    _validate(rows)
    return rows, revision


def saved_guidance(root):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def _save(root, profile_revision, revision, draft):
    if not positions_enabled("local") or type(draft) is not Guidance:
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = _profile(fd, _read_list(fd, "local"))
        rows, actual = _read(fd)
        now = _now()
        if (profile.unmatched or profile.revision != profile_revision or actual != revision
                or draft.identity not in {p.identity for p in profile.positions}
                or (rows and _utc_timestamp(rows[-1].saved_at) >= now)
                or _utc_timestamp(draft.saved_at).date() != now.date()):
            raise ValueError(_BAD)
        updated = (*rows, replace(draft, saved_at=now.isoformat()))
        _validate(updated)
        publish_history(fd, _FILE, _SCHEMA, updated)
        if _read(fd)[0] != updated:
            raise ValueError(_BAD)


def _actual(issuer, row, snapshot, inventory, check, now):
    if row.identity != (issuer.ticker, issuer.sec_cik):
        return None, "Issuer changed"
    if _iso_date(row.end) >= now.date():
        return None, "Quarter still open"
    checked = validated_filing_inventory(inventory, ticker=row.ticker, expected_cik=row.sec_cik, as_of=now)
    if (not checked or check.get("filing_status") != "checked" or check.get("filing_comparison_incomplete")
            or _utc_timestamp(checked["observed_at"]) != _utc_timestamp(check.get("filing_success_at"))):
        return None, "Refresh the filing check in Overview"
    filing = original_period_filing(checked, row.end)
    if not filing or filing["form"] != "10-Q":
        return None, "Need one original 10-Q"
    quarter, issue = _direct_quarter(issuer, snapshot, inventory, now, row.end)
    if not quarter:
        return None, issue
    if conflict := quarter.conflict_message([row]):
        return None, conflict
    if not quarter.matches(row):
        return None, "Check fiscal dates and US GAAP definition"
    return quarter, ""


def _result(row, reported):
    if row.withdrawn:
        return "Withdrawn"
    if reported is None:
        return "—"
    low, high = Decimal(row.low), Decimal(row.high)
    if reported < low:
        return view.exact_usd(low - reported) + " below"
    if reported > high:
        return view.exact_usd(reported - high) + " above"
    return "Within range" if low != high else "Matched"


def _at_lock(rows, entry):
    locked = _utc_timestamp(entry.saved_at)
    return next((r for r in reversed(rows) if r.identity == (entry.ticker, entry.sec_cik)
                 and (r.start, r.end, r.basis) == (entry.start, entry.end, entry.basis)
                 and _utc_timestamp(r.saved_at) < locked), None)


def _outside_boundary(row, target):
    if not row or row.withdrawn:
        return None
    low, high = Decimal(row.low), Decimal(row.high)
    if low <= target <= high:
        return None
    return low if target < low else high


def _boundary_test(row, target, actual=None, *, timing="at lock"):
    """Compare a point outside a range with the closest in-range alternative to that point."""
    boundary = _outside_boundary(row, target)
    if boundary is None:
        return ""
    direction = "below" if target < boundary else "above"
    threshold = (target + boundary) / 2
    detail = (f"Nearest guidance boundary {timing} {view.exact_usd(boundary)} · "
              f"Equal absolute error at {view.exact_usd(threshold)} of revenue. "
              f"My estimate is closer than that boundary for revenue {direction} this level.")
    if actual is None:
        return detail
    mine, reference = abs(actual - target), abs(actual - boundary)
    result = "Same absolute error"
    if mine != reference:
        result = "My estimate was " + view.exact_usd(abs(reference - mine))
        result += " closer" if mine < reference else " farther away"
    return (f"{detail}\nMy absolute error {view.exact_usd(mine)} · Boundary error {view.exact_usd(reference)} · "
            f"{result}")


def _overlap(entry, row):
    if not entry.low_usd or row.withdrawn:
        return ""
    lower = max(Decimal(entry.low_usd), Decimal(row.low))
    upper = min(Decimal(entry.high_usd), Decimal(row.high))
    if lower > upper:
        return f"Ranges are {view.exact_usd(lower - upper)} apart"
    if lower == upper:
        return f"Ranges meet at {view.exact_usd(lower)}"
    return f"Overlap {view.exact_usd(lower)} to {view.exact_usd(upper)}"


def _range_outcome(entry, prior, reported):
    if not prior or not (overlap := _overlap(entry, prior)):
        return ""
    mine = Decimal(entry.high_usd) - Decimal(entry.low_usd)
    guidance = Decimal(prior.high) - Decimal(prior.low)
    included = (entry.range_distance(reported) == 0, _distance(prior, reported) == 0)
    label = {(True, True): "Both ranges", (True, False): "Only my range",
             (False, True): "Only guidance", (False, False): "Neither range"}[included]
    return (f"Ranges at lock · {overlap}\nMy width {view.exact_usd(mine)} · Guidance width "
            f"{view.exact_usd(guidance)}\n{label} included reported revenue of {view.exact_usd(reported)}.")


def render_draft_guidance(st, root, draft):
    """The draft timestamp is a preview cutoff, never an estimate lock."""
    if draft.basis not in _REVENUE:
        return
    try:
        rows, _ = saved_guidance(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify private guidance. Your estimate is still a draft.")
        return
    latest = _at_lock(rows, draft)
    if not latest:
        return
    lines = [f"Guidance at preview · {latest.interval} · Published {latest.published}", latest.wording]
    if not latest.withdrawn:
        target = Decimal(draft.usd)
        lines += [f"My draft · {_result(latest, target)}", _overlap(draft, latest),
                  _boundary_test(latest, target, timing="at preview")]
    st.text("\n".join(filter(None, lines)), width="stretch")
    st.link_button(f"{draft.ticker} · Guidance source · {latest.published}", latest.source,
                   key="hp-guidance-draft-" + draft.sec_cik)
    st.caption("Uses your latest matching transcription saved before this preview. "
               "The comparison can change before you lock the estimate.")


def preview_guidance(st, entries, guidance):
    revenue = [entry for entry in entries if entry.basis in _REVENUE]
    if len(revenue) != 1:
        return
    entry = revenue[0]
    prior = _at_lock(guidance, entry)
    detail = _boundary_test(prior, Decimal(entry.usd))
    overlap = _overlap(entry, prior) if prior else ""
    if detail or overlap:
        st.text("\n".join(filter(None, (detail, overlap))), width="stretch")
        st.link_button(f"{entry.ticker} · Guidance at lock · {prior.published}", prior.source,
                       key="hp-guidance-at-lock-" + entry.sec_cik)
        st.caption("Uses the owner-transcribed range on file at lock. The boundary is a comparison point only.")


def render_guidance_review(st, issuer, period, comparison, snapshot, inventory, check, now, project_root):
    """Compare the guidance actually on record before the revenue lock with subsequent revisions."""
    try:
        rows, _ = saved_guidance(project_root)
    except (ValueError, OSError, RecursionError):
        st.caption("Could not verify management guidance. Check the saved history in Financials.")
        return
    key = issuer.ticker, issuer.sec_cik
    versions = [r for r in rows if r.identity == key and r.end == period.end and _utc_timestamp(r.saved_at) <= now]
    if not versions:
        return
    latest = versions[-1]
    quarter, gap = _actual(issuer, latest, snapshot, inventory, check, now)
    if not quarter or quarter.period.accession != period.accession or quarter.period.source_url != period.source_url:
        st.caption("Management guidance comparison unavailable. " + (gap or "Check the original 10-Q."))
        return
    reported = quarter.figures[latest.basis]
    estimate = next((f for f in comparison.figures if f.basis == latest.basis and quarter.matches(f.entry)
                     and f.reported == reported), None) if comparison else None
    locked = _utc_timestamp(estimate.entry.saved_at) if estimate else None
    prior = _at_lock(versions, estimate.entry) if estimate else None
    st.markdown(f"**{issuer.ticker} · Management guidance and reported revenue**")
    st.text(f"{latest.basis} · Reported {view.exact_usd(reported)} for {latest.start} to {latest.end}")
    if estimate:
        st.text(f"My estimate · {view.exact_usd(estimate.target)} · Locked {locked:%Y-%m-%d %H:%M:%S UTC}")
        if not prior:
            st.caption("No comparable guidance was recorded before this estimate was locked.")
    table = []
    for i, row in enumerate(versions, 1):
        recorded = _utc_timestamp(row.saved_at)
        if recorded.date() >= _iso_date(row.end):
            timing = "Retrospective"
        elif row is prior:
            timing = "On file at estimate lock"
        elif locked and recorded >= locked:
            timing = "Recorded after lock" if recorded > locked else "Same time as lock"
        else:
            timing = "Earlier version" if row is not latest else "Before quarter close"
        estimate_gap = _result(row, estimate.target) if row is prior and not row.withdrawn else "—"
        table.append((str(i), row.published, recorded.date(), timing, row.interval, estimate_gap,
                      _result(row, reported) if not row.withdrawn else "—"))
    fields = ("Version", "Published", "Recorded UTC", "Timing", "Guidance", "My estimate vs range", "Reported vs range")
    st.html(view._wrap(view._table("Revenue guidance at estimate lock", fields, table)))
    if revision := _revision_detail(versions, reported):
        st.text(revision, width="stretch")
    if estimate and (detail := _boundary_test(prior, estimate.target, reported)):
        st.text(detail, width="stretch")
    if estimate and (outcome := _range_outcome(estimate.entry, prior, reported)):
        st.text(outcome, width="stretch")
        st.caption("A wider interval can include more outcomes. Compare the point errors as well.")
    if latest.withdrawn:
        st.caption("The latest transcription marks guidance as withdrawn. All earlier ranges are historical.")
    elif prior and prior is not latest and not prior.withdrawn:
        low = Decimal(latest.low) - Decimal(prior.low)
        high = Decimal(latest.high) - Decimal(prior.high)
        st.text(f"Latest range vs the range at lock · Lower bound {view.exact_usd(low, signed=True)} · "
                f"Upper bound {view.exact_usd(high, signed=True)}")
    st.caption("Owner transcriptions. Only the last version saved strictly before your estimate can be used "
               "to compare your forecast. Later entries can still be compared with the filing.")
    with st.container(horizontal=True):
        for index, row in enumerate(versions, 1):
            if row is prior or row is latest or (revision and index == 1):
                st.link_button(f"Guidance {index} · {row.published}", row.source,
                               key=f"hp-post-guide-{issuer.sec_cik}-{index}")


def _distance(row, value):
    """USD outside the nearest bound. Widening a range can reduce this distance."""
    return max(Decimal(row.low) - value, value - Decimal(row.high), Decimal(0))


def _midpoint_error(row, value):
    return abs((Decimal(row.low) + Decimal(row.high)) / 2 - value)


def _revision_detail(versions, value):
    """Compare only prospective, uninterrupted versions of one checked quarter."""
    if (value is None or len(versions) < 2 or any(r.withdrawn for r in versions)
            or _utc_timestamp(versions[-1].saved_at).date() >= _iso_date(versions[-1].end)):
        return ""
    first, last = versions[0], versions[-1]
    gap, final_gap = _distance(first, value), _distance(last, value)
    error, final_error = _midpoint_error(first, value), _midpoint_error(last, value)
    result = (f"First to last guidance · Range gap {view.exact_usd(gap)} to {view.exact_usd(final_gap)} · "
              f"Midpoint absolute error {view.exact_usd(error)} to {view.exact_usd(final_error)}. "
              "The midpoint is a calculated reference.")
    if final_gap < gap and final_error >= error:
        result += " The gap narrowed without a closer midpoint."
    return result


def _departures(st, comparable, root, now):
    """Use only the same successfully matched rounds as the management track record."""
    if len(comparable) < 2:
        return
    try:
        entries, _ = expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Personal forecasts unavailable. Check saved expectations before comparing to guidance.")
        return
    table, groups, sources = [], {}, []
    for versions, report in comparable:
        first = versions[0]
        matches = [e for e in entries if e.basis == first.basis and _utc_timestamp(e.saved_at) <= now
                   and report.matches(e)]
        if len(matches) != 1:
            continue
        entry = matches[0]
        prior = _at_lock(versions, entry)
        target = Decimal(entry.usd)
        boundary = _outside_boundary(prior, target)
        if boundary is None:
            continue
        actual = report.figures[entry.basis]
        saved = _utc_timestamp(entry.saved_at).date()
        timing = "Before" if saved < _iso_date(entry.start) else "During"
        side = "Above" if target > boundary else "Below"
        difference = abs(actual - boundary) - abs(actual - target)
        groups.setdefault((timing, side), []).append(difference)
        result = "Tied" if not difference else ("Closer by " if difference > 0 else "Farther by ") + view.exact_usd(
            abs(difference))
        table.append((entry.end, saved, side, view.exact_usd(target), view.exact_usd(boundary),
                      view.exact_usd(actual), result))
        sources.append((prior, report.period))
    if not table:
        return
    st.markdown("**Did my estimates outside guidance come closer?**")
    headers = ("Quarter end", "Locked UTC", "Side", "My estimate", "Nearest bound", "Reported", "Absolute error")
    st.html(view._wrap(view._table("Outside guidance at lock", headers, table)))
    st.caption(f"{len(table)} of {len(comparable)} comparable quarters had a personal estimate outside the range "
               "saved before lock. Compare each estimate with its nearest boundary using the same reported revenue. "
               "A small sample cannot establish forecasting skill.")
    for (timing, side), results in groups.items():
        st.caption(f"{timing} the quarter · {side} guidance · {sum(d > 0 for d in results)} closer · "
                   f"{sum(d < 0 for d in results)} farther · {results.count(0)} tied")
    with st.expander("Check the sources for these estimates"):
        for prior, period in sources:
            with st.container(horizontal=True):
                key = f"hp-guidance-compare-{prior.sec_cik}-{period.end}"
                st.link_button(f"Boundary source · {prior.published}", prior.source, key=key + "-prior")
                st.link_button(f"Reported quarter · {period.end}", period.source_url, key=key + "-actual")


def _track_record(st, issuer, rows, selected, selected_report, snapshot, inventory, check, now, root):
    by_end = {}
    for row in rows:
        if (row.identity == selected.identity and row.basis == selected.basis
                and _iso_date(row.end) < now.date() and _utc_timestamp(row.saved_at) <= now):
            by_end.setdefault(row.end, []).append(row)
    if len(by_end) < 2:
        return
    table, comparable = [], []
    inside = withdrawn = late = updated = closer = 0
    for end in sorted(by_end, reverse=True)[:4]:
        versions = by_end[end]
        first, last = versions[0], versions[-1]
        if any(r.withdrawn for r in versions):
            withdrawn += 1
            reason = "Withdrawal recorded"
        elif _utc_timestamp(last.saved_at).date() >= _iso_date(end):
            late += 1
            reason = "Retrospective entry"
        else:
            report = (selected_report if end == selected.end
                      else _actual(issuer, last, snapshot, inventory, check, now)[0])
            if report:
                comparable.append((versions, report))
                value = report.figures[last.basis]
                start, finish = _distance(first, value), _distance(last, value)
                inside += finish == 0
                width = midpoint = "—"
                change = "Single range"
                if len(versions) > 1:
                    updated += 1
                    closer += finish < start
                    difference = (Decimal(last.high) - Decimal(last.low)) - (Decimal(first.high) - Decimal(first.low))
                    width = view.exact_usd(difference, signed=True)
                    saved = _midpoint_error(first, value) - _midpoint_error(last, value)
                    midpoint = view.exact_usd(saved, signed=True)
                    change = "Closer" if finish < start else "Farther" if finish > start else "Same gap"
                    if finish < start and saved <= 0:
                        change = "Closer only at the boundary"
                table.append((end, view.exact_usd(value), _result(first, value), _result(last, value),
                              width, change, midpoint))
                continue
            reason = "Check 10-Q and definition"
        table.append((end, "—", "—", "—", "—", reason, "—"))
    matched = len(comparable)
    st.markdown("**Did revisions bring the range closer to revenue?**")
    st.caption(f"{selected.basis} · Latest {len(table)} closed quarters with entries · {matched} comparable · "
               f"{withdrawn} with a withdrawal · {late} retrospective · "
               f"{len(table) - matched - withdrawn - late} missing a verified match")
    columns = ("Quarter end", "Reported", "vs first range", "vs last range", "Width change", "Range gap",
               "Midpoint error saved")
    st.html(view._wrap(view._table("Management guidance across quarters", columns, table)))
    if matched:
        message = f"Reported revenue landed inside the last range in {inside} of {matched} comparable quarters."
        if updated:
            message += f" Revisions reduced the gap in {closer} of {updated} revised quarters."
            message += " Positive error saved means the calculated midpoint moved closer to reported revenue."
        st.caption(message + " Gaps measure dollars outside the nearest bound. Widening a range can reduce the gap.")
    _departures(st, comparable, root, now)


def _history(st, issuer, rows, snapshot, inventory, check, now, root):
    ends = sorted({r.end for r in rows}, reverse=True)
    if not ends:
        return None
    selected = st.selectbox("Guidance quarter ending", ends, key=f"hp-guide-end-{issuer.sec_cik}-{len(rows)}")
    versions = [r for r in rows if r.end == selected]
    latest = versions[-1]
    report, issue = _actual(issuer, latest, snapshot, inventory, check, now)
    _track_record(st, issuer, rows, latest, report, snapshot, inventory, check, now, root)
    value = report.figures[latest.basis] if report else None
    st.text(f"{latest.ticker} · {latest.start} to {latest.end} · {latest.basis} · Latest guidance {latest.interval}")
    if report:
        st.link_button(f"Reported {view.exact_usd(value)} · 10-Q filed {report.period.filed}",
                       report.period.source_url, key="hp-guide-report-" + issuer.sec_cik)
    else:
        st.caption(issue)
    table = []
    for i, row in enumerate(versions, 1):
        saved = _utc_timestamp(row.saved_at).date()
        timing = "Retrospective" if saved >= _iso_date(row.end) else "Before quarter close"
        table.append((str(i), row.published, str(saved), timing, row.interval, _result(row, value)))
    st.html(view._wrap(view._table("Guidance revisions",
                                   ("Version", "Published", "Recorded UTC", "Entry timing", "USD", "Reported vs range"),
                                   table)))
    if revision := _revision_detail(versions, value):
        st.text(revision, width="stretch")
    if latest.withdrawn:
        st.caption("The latest entry withdrew guidance. Earlier ranges are shown for history only.")
    for i, row in enumerate(versions, 1):
        st.text(f"Version {i} · {row.wording}", width="stretch")
        st.link_button(f"Source {i} · {row.published}", row.source, key=f"hp-guide-ref-{row.sec_cik}-{row.end}-{i}")
    return latest


def render_guidance(st, issuers, profile, snapshots, inventories, checks, *, project_root, now):
    if not issuers or not positions_enabled("local") or profile.unmatched:
        return
    with st.expander("Management guidance", key="hp-guidance", on_change="rerun") as panel:
        if not panel.open:
            return
        try:
            rows, revision = saved_guidance(project_root)
        except (OSError, ValueError, RecursionError):
            st.warning("Saved guidance could not be verified. Existing records have been left unchanged.")
            return
        held = {(i.ticker, i.sec_cik): i for i in issuers}
        key = st.selectbox("Guidance for", list(held), format_func=lambda k: k[0], key="hp-guide-issuer")
        st.caption("Transcribe management’s quarterly US GAAP revenue guidance from a dated public source. "
                   "Exclude adjusted or segment figures. Only the reported result comes from verified statements. "
                   "Guidance stays separate from personal forecasts.")
        if st.session_state.pop("hp-guide-saved", None) == key:
            st.success("Guidance saved privately on this Mac.")
        active = [r for r in rows if r.identity == key and _utc_timestamp(r.saved_at) <= now]
        prior = _history(st, held[key], active, snapshots.get(key), inventories.get(key), checks.get(key, {}), now,
                         project_root)
        scope = key, profile.revision, revision
        prefix = "hp-guide-" + sha256(repr(scope).encode()).hexdigest()[:20]
        choices = ["New quarter"]
        if prior:
            choices.append("Update selected quarter")
            if not prior.withdrawn:
                choices.append("Withdraw selected guidance")
        action = st.selectbox("Record guidance", choices, key=prefix + "-action")
        if action == "New quarter":
            prior = None
        withdrawn = action == "Withdraw selected guidance"
        prefix += "-" + (prior.end if prior else "new") + "-" + str(withdrawn)
        if prior:
            start, end, basis = _iso_date(prior.start), _iso_date(prior.end), prior.basis
        else:
            left, right = st.columns(2)
            start = left.date_input("Guidance quarter starts", None, key=prefix + "-start")
            end = right.date_input("Guidance quarter ends", None, key=prefix + "-end")
            basis = st.selectbox("Revenue definition", list(_REVENUE), format_func=_REVENUE.get,
                                 key=prefix + "-basis")
        published = st.date_input("Management publication date", None, max_value=now.date(), key=prefix + "-date")
        low = high = ""
        if not withdrawn:
            left, right = st.columns(2)
            low = left.text_input("Lower bound in full USD", key=prefix + "-low", max_chars=19).strip()
            high = right.text_input("Upper bound in full USD", key=prefix + "-high", max_chars=19,
                                    help="For a single figure enter the same amount twice.").strip()
        wording = st.text_input("Management wording and qualifications", key=prefix + "-words", max_chars=360).strip()
        source = st.text_input("Public issuer source URL", key=prefix + "-url", max_chars=600).strip()
        if not all((start, end, published, wording, source)) or (not withdrawn and not (low and high)):
            return
        if not prior and any(r.end == str(end) for r in active):
            st.warning("Choose this quarter above to record a revision.")
            return
        try:
            draft = Guidance(*key, str(start), str(end), basis, str(published), low, high, withdrawn,
                             wording, source, now.isoformat())
            _validate((*active, draft))
        except (ValueError, TypeError):
            st.warning("Use a direct quarter, ordered USD amounts without commas and a public HTTPS document. "
                       "The publication must predate quarter end and follow any earlier version.")
            return
        timing = "Retrospective" if now.date() >= end else "Before quarter close"
        st.text(f"{key[0]} · {start} to {end} · {basis} · {draft.interval}\nPublished {published} · {timing}\n"
                f"{wording}\n{source}", width="stretch")
        receipt = prefix + sha256(repr(dict(asdict(draft), saved_at=str(now.date()))).encode()).hexdigest()[:20]
        reviewed = st.checkbox("I checked this transcription against the issuer source", key=receipt + "-confirm")
        if st.button("Save guidance", disabled=not reviewed, key=receipt + "-save") and reviewed:
            try:
                _save(project_root, profile.revision, revision, draft)
            except (OSError, ValueError, RecursionError):
                st.warning("Could not verify the save. Check the holding and guidance history before retrying.")
                return
            st.session_state["hp-guide-saved"] = key
            st.rerun()
