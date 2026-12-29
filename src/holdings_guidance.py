"""Owner-transcribed quarterly revenue guidance with a separate, dated revision history."""
from dataclasses import asdict, dataclass, field, replace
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


def _checked_inventory(issuer, inventory, check, now):
    checked = validated_filing_inventory(inventory, ticker=issuer.ticker, expected_cik=issuer.sec_cik, as_of=now)
    if (checked and check.get("filing_status") == "checked" and not check.get("filing_comparison_incomplete")
            and _utc_timestamp(checked["observed_at"]) == _utc_timestamp(check.get("filing_success_at"))):
        return checked


def _actual(issuer, row, snapshot, inventory, check, now):
    if row.identity != (issuer.ticker, issuer.sec_cik):
        return None, "Issuer changed"
    if _iso_date(row.end) >= now.date():
        return None, "Quarter still open"
    checked = _checked_inventory(issuer, inventory, check, now)
    if not checked:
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


def recording_gap(row, locked):
    """A publication date cannot establish when the owner saw a later transcription."""
    if not locked or _utc_timestamp(row.saved_at) < locked:
        return ""
    published = _iso_date(row.published)
    if published > locked.date():
        return ""
    return "Published earlier" if published < locked.date() else "Same day · order unknown"


def render_recording_gaps(st, pairs, *, preview=False):
    rows, sources, ends = [], [], set()
    for entry, versions in pairs:
        locked = _utc_timestamp(entry.saved_at)
        for guide in versions:
            if (guide.identity != (entry.ticker, entry.sec_cik)
                    or (guide.start, guide.end, guide.basis) != (entry.start, entry.end, entry.basis)):
                continue
            if note := recording_gap(guide, locked):
                rows.append((guide.ticker, guide.end, guide.published, locked.date(),
                             _utc_timestamp(guide.saved_at).date(), note, guide.interval))
                sources.append(guide)
                ends.add((guide.identity, guide.end))
    if not rows:
        return
    if preview:
        st.caption(f"Guidance was entered late for {len(ends)} comparable quarter{'s' if len(ends) != 1 else ''}. "
                   "Check for a newer release or a withdrawal before locking this estimate.")
    with st.expander("Which guidance was missing from my record at lock?"):
        columns = ("Holding", "Quarter end", "Published", "Lock · UTC", "Recorded · UTC", "Timing", "Guidance")
        st.html(view._wrap(view._table("Guidance missing from the record at lock", columns, rows)))
        st.caption("These transcriptions were saved at or after lock. A publication date cannot tell you "
                   "whether you saw an update before locking your estimate. Your original comparison stays fixed.")
        for guide in sources:
            st.link_button(f"Timing source · {guide.ticker} · {guide.published}", guide.source,
                           key=f"hp-timing-guide-{preview}-{guide.sec_cik}-{guide.end}-{guide.published}")


def _outside_boundary(row, target):
    if not row or row.withdrawn:
        return None
    low, high = Decimal(row.low), Decimal(row.high)
    if low <= target <= high:
        return None
    return low if target < low else high


def crossed_boundary(row, earlier, updated):
    """One estimate must be inside (including endpoints) and the other outside."""
    old, new = _outside_boundary(row, earlier), _outside_boundary(row, updated)
    if (old is None) == (new is None):
        return None
    return (old, "inside") if new is None else (new, "outside")


@dataclass(frozen=True)
class _GuidanceReversal:
    earlier: Decimal
    updated: Decimal
    low: Decimal
    high: Decimal

    @property
    def direction(self):
        return "below to above" if self.updated > self.high else "above to below"

    @property
    def edge(self):
        return ("upper", self.high) if self.updated > self.high else ("lower", self.low)

    def preview(self):
        # To beat all references, the strictest midpoint is with the last bound crossed.
        name, edge = self.edge
        side = "above" if self.updated > edge else "below"
        threshold = view.exact_usd((self.updated + edge) / 2)
        return (f"Moved from {self.direction} guidance. The draft beats your recalled amount and both "
                f"bounds only {side} {threshold} of revenue. At that amount it ties the {name} bound.")

    def result(self, reported):
        recall, low, high, lock = (abs(reported - amount) for amount in
                                   (self.earlier, self.low, self.high, self.updated))
        name, edge = self.edge
        closer = lock < min(recall, low, high)
        if closer:
            verdict = "Closer than all three"
        elif lock == abs(reported - edge):
            verdict = f"Tied the {name} bound"
        else:
            verdict = f"The {name} bound was closer than the locked estimate"
        return closer, (f"Absolute errors · Recalled {view.exact_usd(recall)} · Lower bound {view.exact_usd(low)} · "
                        f"Upper bound {view.exact_usd(high)} · Locked {view.exact_usd(lock)} · {verdict}")


def guidance_reversal(row, earlier, updated):
    if row and not row.withdrawn:
        low, high = Decimal(row.low), Decimal(row.high)
        if min(earlier, updated) < low < high < max(earlier, updated):
            return _GuidanceReversal(earlier, updated, low, high)
    return None


def _draft_boundary(draft, guide, target):
    if draft.before_lesson_usd:
        earlier = Decimal(draft.before_lesson_usd)
        if reversal := guidance_reversal(guide, earlier, target):
            return reversal.preview()
        crossing = crossed_boundary(guide, earlier, target)
        if crossing:
            bound, side = crossing
            intro = f"Moved {side} guidance at {view.exact_usd(bound)}. "
            if target == bound:
                return intro + "The draft always ties the crossed boundary."
            # The boundary lies between the two estimates, so its tie is the stricter test.
            direction = "above" if target > bound else "below"
            threshold = view.exact_usd((target + bound) / 2)
            return (intro + "Compared with your recalled estimate and the crossed boundary, "
                    f"the draft is closer than both only {direction} {threshold} of revenue. "
                    "At that level the draft ties the boundary.")
    return _boundary_test(guide, target, timing="at preview")


def _departure_outcome(row, target, actual):
    """Assess the side of the original range separately from distance to its nearest boundary."""
    boundary = _outside_boundary(row, target)
    if boundary is None:
        return ""
    if _outside_boundary(row, actual) is None:
        return "Inside guidance"
    if (target > boundary) != (actual > boundary):
        return "Opposite side"
    if target == actual:
        return "Exact estimate"
    gap = abs(target - boundary) - abs(actual - boundary)
    direction = "overestimated" if gap > 0 else "underestimated"
    return f"Same side · Gap {direction} by {view.exact_usd(abs(gap))}"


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
    return (f"{detail}\n{_departure_outcome(row, target, actual)}\n"
            f"My absolute error {view.exact_usd(mine)} · Boundary error {view.exact_usd(reference)} · "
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


def _coverage_inputs(original, new_low, new_high, value):
    """Change each input independently. Return which substitutions reproduce the new coverage."""
    low, high = Decimal(original.low), Decimal(original.high)
    new_low, new_high = Decimal(new_low), Decimal(new_high)
    inside = new_low <= value <= new_high
    # Work with twice the midpoint error so a half-cent boundary stays exact.
    midpoint_only = (abs(2 * value - new_low - new_high) <= high - low) == inside
    width_only = (abs(2 * value - low - high) <= new_high - new_low) == inside
    return midpoint_only, width_only


def range_coverage(entry, prior, reported):
    """Use inclusive endpoints and compare widths only within one forecast and its original guidance."""
    if not prior or prior.withdrawn or not entry.low_usd:
        return None
    mine = Decimal(entry.high_usd) - Decimal(entry.low_usd)
    guidance = Decimal(prior.high) - Decimal(prior.low)
    included = (entry.range_distance(reported) == 0, _distance(prior, reported) == 0)
    label = {(True, True): "Both ranges", (True, False): "Only my range",
             (False, True): "Only guidance", (False, False): "Neither range"}[included]
    width = change = "—"
    if included[0] != included[1]:
        difference = mine - guidance if included[0] else guidance - mine
        width = "Wider" if difference > 0 else "Narrower" if difference < 0 else "Same width"
        inputs = _coverage_inputs(prior, entry.low_usd, entry.high_usd, reported)
        change = {(True, True): "Either alone", (False, False): "Both needed",
                  (True, False): "My midpoint alone", (False, True): "My width alone"}[inputs]
    return mine, guidance, label, width, change


def _range_outcome(entry, prior, reported):
    coverage = range_coverage(entry, prior, reported)
    if coverage is None:
        return ""
    mine, guidance, label, _, change = coverage
    overlap = _overlap(entry, prior)
    detail = f"\nWhich change from guidance flips coverage? {change}." if change != "—" else ""
    return (f"Ranges at lock · {overlap}\nMy width {view.exact_usd(mine)} · Guidance width "
            f"{view.exact_usd(guidance)}\n{label} included reported revenue of {view.exact_usd(reported)}.{detail}")


def _preview_receipt(entry, rows, ends=(), first=None):
    # An empty match also matters if the first guidance is recorded after preview.
    prior = tuple(r for r in rows if r.identity == (entry.ticker, entry.sec_cik)
                  and r.basis == entry.basis and r.end in ends)
    # An earlier transcription or withdrawal can change the comparison even if the latest range is identical.
    path = tuple(r for r in rows if first and r.identity == (entry.ticker, entry.sec_cik)
                 and (r.start, r.end, r.basis) == (entry.start, entry.end, entry.basis)
                 and _utc_timestamp(r.saved_at) < _utc_timestamp(entry.saved_at))
    scope = entry.ticker, entry.sec_cik, entry.start, entry.end, entry.basis, _at_lock(rows, entry), prior, first, path
    return ends, first is not None, sha256(repr(scope).encode()).hexdigest()


def guidance_still_matches(fd, entry, receipt, *, confirmed):
    """The estimate writer already holds the exclusive lock on the same directory."""
    if not isinstance(receipt, tuple) or len(receipt) != 3:
        return False
    first = None
    try:
        rows, _ = _read(fd)
        if receipt[1]:
            from src.holdings_first_estimates import _read as read_firsts, _same
            if not confirmed:
                return False
            firsts, _ = read_firsts(fd, _utc_timestamp(entry.saved_at))
            first = next((f for f in firsts if _same(f, entry)), None)
    except (OSError, ValueError, RecursionError):
        return False
    return receipt == _preview_receipt(entry, rows, receipt[0], first)


def _error_comparison(actual, target, boundary):
    difference = abs(actual - boundary) - abs(actual - target)
    result = "Tied" if not difference else ("Closer by " if difference > 0 else "Farther by ") + view.exact_usd(
        abs(difference))
    return difference, result


def inside_midpoint(row, target):
    """The range midpoint is a calculated reference, including when the estimate is at a bound."""
    if row and not row.withdrawn and Decimal(row.low) <= target <= Decimal(row.high):
        return (Decimal(row.low) + Decimal(row.high)) / 2


def _inside_test(row, target, actual=None):
    midpoint = inside_midpoint(row, target)
    if midpoint is None:
        return ""
    if target == midpoint:
        return f"My estimate is the same as the calculated midpoint of guidance ({view.exact_usd(midpoint)})."
    side = "above" if target > midpoint else "below"
    tie = view.exact_usd((target + midpoint) / 2)
    message = (f"Calculated guidance midpoint · {view.exact_usd(midpoint)}. "
               f"My estimate is closer only for revenue {side} {tie}. At that amount the errors tie.")
    if actual is not None:
        message += f"\nAgainst reported revenue · {_error_comparison(actual, target, midpoint)[1]}"
    return message


def render_inside_guidance(st, cases, title, *, portfolio=False):
    rows, groups = [], {}
    for entry, prior, actual in cases:
        target = Decimal(entry.usd)
        midpoint = inside_midpoint(prior, target)
        if midpoint is None:
            continue
        timing = "Before" if _utc_timestamp(entry.saved_at).date() < _iso_date(entry.start) else "During"
        side = "Above" if target > midpoint else "Below" if target < midpoint else "At"
        difference, result = _error_comparison(actual, target, midpoint)
        if target != midpoint:
            groups.setdefault((timing, side), []).append(difference)
        issuer = (entry.ticker,) if portfolio else ()
        rows.append((*issuer, entry.end, timing, side, view.exact_usd(target), view.exact_usd(midpoint),
                     view.exact_usd(actual), result))
    if not rows:
        return
    columns = (("Holding",) if portfolio else ()) + (
        "Quarter end", "Locked", "vs midpoint", "My estimate", "Midpoint", "Reported", "Absolute error vs midpoint")
    st.html(view._wrap(view._table(title, columns, rows)))
    st.caption("Inside includes both endpoints. The midpoint is calculated from the range on file at lock. "
               "Management may have had a different expectation. Identical estimates stay out of the counts.")
    for (timing, side), results in groups.items():
        st.caption(f"{timing} the quarter · {side} midpoint · {sum(d > 0 for d in results)} closer · "
                   f"{sum(d < 0 for d in results)} farther · {results.count(0)} tied")


def _draft_examples(st, draft, latest, rows, history):
    amount = Decimal(draft.usd)
    boundary = _outside_boundary(latest, amount)
    midpoint = inside_midpoint(latest, amount)
    compare_inside = midpoint is not None and amount != midpoint
    if boundary is None and not draft.low_usd and not compare_inside:
        return
    above = boundary is not None and amount > boundary
    table, ranges, inside, sources = [], [], [], []
    for entry, report in history:
        versions = [r for r in rows if r.identity == (draft.ticker, draft.sec_cik)
                    and r.basis == draft.basis and r.end == entry.end]
        if (not versions or any(r.withdrawn for r in versions)
                or _utc_timestamp(versions[-1].saved_at).date() >= _iso_date(entry.end)):
            continue
        prior = _at_lock(versions, entry)
        target = Decimal(entry.usd)
        bound = _outside_boundary(prior, target)
        same_side = boundary is not None and bound is not None and (target > bound) == above
        actual = report.figures[entry.basis]
        coverage = range_coverage(entry, prior, actual) if draft.low_usd else None
        middle = inside_midpoint(prior, target)
        similar = (compare_inside and middle is not None and target != middle
                   and (target > middle) == (amount > midpoint))
        if not same_side and not coverage and not similar:
            continue
        if similar:
            inside.append((entry, prior, actual))
        if same_side:
            _, result = _error_comparison(actual, target, bound)
            table.append((entry.end, view.exact_usd(target), view.exact_usd(bound), view.exact_usd(actual),
                          _departure_outcome(prior, target, actual), result))
        if coverage:
            mine, guidance, label, width, change = coverage
            ranges.append((entry.end, view.exact_usd(mine), view.exact_usd(guidance), view.exact_usd(actual),
                           label, width, change))
        sources.append((entry, prior, report.period))
    if not sources:
        return
    side = "above" if above else "below"
    timing = "before" if _utc_timestamp(draft.saved_at).date() < _iso_date(draft.start) else "during"
    title = ("How did my earlier revenue ranges compare with guidance?" if ranges
             else "When I also estimated inside guidance on this side of the midpoint" if inside
             else f"When I also estimated {side} guidance · {len(table)} matched")
    with st.expander(title):
        st.caption(f"From your last four estimates made {timing} the quarter for this revenue definition. "
                   "Each comparison uses the guidance on file at lock. A small sample cannot establish skill.")
        if ranges:
            columns = ("Quarter end", "My width", "Guidance width", "Reported", "Covered revenue", "Covering range",
                       "What flips coverage?")
            st.html(view._wrap(view._table("Earlier revenue ranges at lock", columns, ranges)))
            st.caption("Starting from guidance, test your range midpoint and width separately. "
                       "Which business uncertainty explains the width of your new draft?")
        if table:
            st.caption(f"Earlier point estimates {side} guidance compared with the nearest boundary.")
            columns = ("Quarter end", "Estimate", "Nearest bound", "Reported", "Result vs range at lock", "Absolute error")
            st.html(view._wrap(view._table("Similar estimates outside guidance", columns, table)))
        render_inside_guidance(st, inside, "Similar estimates inside guidance")
        _departure_sources(st, sources, "hp-draft-compare")


def render_draft_guidance(st, root, draft, *, history=(), firsts=()):
    """Return the save receipt and the active range from the same preview cutoff."""
    if draft.basis not in _REVENUE:
        return None, None
    try:
        rows, _ = saved_guidance(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify private guidance. Check the guidance history and preview again before saving.")
        return "unverified", None
    latest = _at_lock(rows, draft)
    render_recording_gaps(st, ((entry, rows) for entry, _ in history), preview=True)
    first = None
    if latest and firsts:
        from src.holdings_first_estimates import _same
        first = next((f for f in firsts if _same(f, draft)), None)
    # A first backfill for a checked quarter can change the reminder even without current guidance.
    receipt = _preview_receipt(draft, rows, tuple(entry.end for entry, _ in history), first)
    if not latest:
        _draft_examples(st, draft, latest, rows, history)
        return receipt, None
    lines = [f"Guidance at preview · {latest.interval} · Published {latest.published}", latest.wording]
    if not latest.withdrawn:
        target = Decimal(draft.usd)
        lines += [f"My draft · {_result(latest, target)}", _overlap(draft, latest),
                  _draft_boundary(draft, latest, target), _inside_test(latest, target)]
        if draft.low_usd:
            mine = Decimal(draft.high_usd) - Decimal(draft.low_usd)
            guidance = Decimal(latest.high) - Decimal(latest.low)
            lines.append(f"Draft width {view.exact_usd(mine)} · Guidance width {view.exact_usd(guidance)}")
    st.text("\n".join(filter(None, lines)), width="stretch")
    st.link_button(f"{draft.ticker} · Guidance source · {latest.published}", latest.source,
                   key="hp-guidance-draft-" + draft.sec_cik)
    st.caption("Uses your latest matching transcription saved before this preview. "
               "The comparison can change before you lock the estimate.")
    if first:
        from src.holdings_guidance_offsets import render_preview
        render_preview(st, first, draft, rows)
    _draft_examples(st, draft, latest, rows, history)
    return receipt, None if latest.withdrawn else latest


def preview_guidance(st, entries, guidance):
    revenue = [entry for entry in entries if entry.basis in _REVENUE]
    if len(revenue) != 1:
        return
    entry = revenue[0]
    prior = _at_lock(guidance, entry)
    detail = _boundary_test(prior, Decimal(entry.usd)) or _inside_test(prior, Decimal(entry.usd))
    overlap = _overlap(entry, prior) if prior else ""
    if detail or overlap:
        st.text("\n".join(filter(None, (detail, overlap))), width="stretch")
        st.link_button(f"{entry.ticker} · Guidance at lock · {prior.published}", prior.source,
                       key="hp-guidance-at-lock-" + entry.sec_cik)
        st.caption("Uses the owner-transcribed range on file at lock. The boundary and midpoint are comparison points.")


def _interruption_sources(versions):
    """Keep the withdrawal and the first new range together, even after another revision."""
    return tuple(row for i, row in enumerate(versions) if row.withdrawn or (i and versions[i - 1].withdrawn))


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
    table, delayed = [], False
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
        if note := recording_gap(row, locked):
            timing += " · " + note
            delayed = True
        estimate_gap = _result(row, estimate.target) if row is prior and not row.withdrawn else "—"
        table.append((str(i), row.published, recorded.date(), timing, row.interval, estimate_gap,
                      _result(row, reported) if not row.withdrawn else "—"))
    fields = ("Version", "Published", "Recorded UTC", "Timing", "Guidance", "My estimate vs range", "Reported vs range")
    st.html(view._wrap(view._table("Revenue guidance at estimate lock", fields, table)))
    if delayed:
        st.caption("Some transcriptions were unavailable at lock. An earlier or same-day publication date "
                   "does not show when you saw the guidance. These entries cannot change the original comparison.")
    if revision := _revision_detail(versions, reported):
        st.text(revision, width="stretch")
    if estimate and (detail := (_boundary_test(prior, estimate.target, reported)
                                or _inside_test(prior, estimate.target, reported))):
        st.text(detail, width="stretch")
    if estimate and (outcome := _range_outcome(estimate.entry, prior, reported)):
        st.text(outcome, width="stretch")
        st.caption("A wider interval can include more outcomes. Compare the point errors as well.")
    interruptions = _interruption_sources(versions)
    if latest.withdrawn:
        st.caption("The latest transcription marks guidance as withdrawn. All earlier ranges are historical.")
    elif prior and prior is not latest and not prior.withdrawn:
        if any(row.withdrawn and _utc_timestamp(row.saved_at) >= locked for row in interruptions):
            st.caption("A withdrawal interrupted guidance. Compare each range with reported revenue separately.")
        elif _utc_timestamp(latest.saved_at).date() >= _iso_date(latest.end):
            st.caption("The latest guidance was recorded on or after quarter end. It stays outside revision comparisons.")
        else:
            low = Decimal(latest.low) - Decimal(prior.low)
            high = Decimal(latest.high) - Decimal(prior.high)
            st.text(f"Latest range vs the range at lock · Lower bound {view.exact_usd(low, signed=True)} · "
                    f"Upper bound {view.exact_usd(high, signed=True)}")
    st.caption("Owner transcriptions. Only the last version saved strictly before your estimate can be used "
               "to compare your forecast. Later entries can still be compared with the filing.")
    show_path = returned_range(versions, reported)
    with st.container(horizontal=True):
        for index, row in enumerate(versions, 1):
            if show_path or row is prior or row is latest or row in interruptions or (revision and index == 1):
                st.link_button(f"Guidance {index} · {row.published}", row.source,
                               key=f"hp-post-guide-{issuer.sec_cik}-{index}")
    if prior and not prior.withdrawn:
        return estimate, prior


def _distance(row, value):
    """Distance outside the nearest bound. Widening a range can reduce this distance."""
    return max(Decimal(row.low) - value, value - Decimal(row.high), Decimal(0))


def coverage_change(first, last, value):
    """For comparable active ranges, change one input at a time from the original bounds."""
    if first.withdrawn or last.withdrawn or value is None:
        return ""
    inside = _distance(last, value) == 0
    if (_distance(first, value) == 0) == inside:
        return ""
    midpoint_only, width_only = _coverage_inputs(first, last.low, last.high, value)
    side = "inside" if inside else "outside"
    if midpoint_only and width_only:
        return f"Either change alone would put the result {side} the range."
    if not (midpoint_only or width_only):
        return f"Both changes were needed to move the result {side} the range."
    factor = "midpoint" if midpoint_only else "width"
    return f"The new {factor} alone would put the result {side} the range."


@dataclass
class RangeOutcomes:
    """Count a fixed result against both sets of bounds for each eligible quarter."""
    initial: int = 0
    final: int = 0
    both: int = 0
    neither: int = 0
    changes: list[str] = field(default_factory=list)

    def add(self, first, last, value):
        start, finish = _distance(first, value), _distance(last, value)
        self.initial += start == 0
        self.final += finish == 0
        if start == finish == 0:
            self.both += 1
        elif start and finish:
            self.neither += 1
        else:
            outside, version, inside = (first, "original", "latest") if start else (last, "revised", "first")
            side = f"Below the {version} floor" if value < Decimal(outside.low) else f"Above the {version} ceiling"
            self.changes.append(f"{first.end} · {side}, inside the {inside} range. "
                                + coverage_change(first, last, value))
        return start, finish

    def render_changes(self, st):
        if not self.changes:
            return
        st.caption(f"Both ranges {self.both} · First only {self.initial - self.both} · "
                   f"Latest only {self.final - self.both} · Neither {self.neither}")
        for change in self.changes:
            st.caption(change)


def _midpoint_error(row, value):
    return abs((Decimal(row.low) + Decimal(row.high)) / 2 - value)


def _same_bounds(first, last):
    """Compare the endpoints of two active ranges, independent of rounding in the displayed width."""
    return (Decimal(first.low), Decimal(first.high)) == (Decimal(last.low), Decimal(last.high))


def returned_range(versions, value):
    """Hold the result fixed across changes in one validated, uninterrupted guidance history."""
    if (value is None or len(versions) < 3 or any(v.withdrawn for v in versions)
            or _utc_timestamp(versions[-1].saved_at).date() >= _iso_date(versions[-1].end)
            or not _same_bounds(versions[0], versions[-1])):
        return ""
    changed = [versions[0]]
    for version in versions[1:]:
        if not _same_bounds(changed[-1], version):
            changed.append(version)
    if len(changed) == 1:
        return ""

    def side(row):
        return "Below" if value < Decimal(row.low) else "Above" if value > Decimal(row.high) else "Inside"

    return "Returned to original range · " + " → ".join(map(side, changed))


def _revision_detail(versions, value):
    """Compare only prospective, uninterrupted versions of one checked quarter."""
    if (value is None or len(versions) < 2 or any(r.withdrawn for r in versions)
            or _utc_timestamp(versions[-1].saved_at).date() >= _iso_date(versions[-1].end)):
        return ""
    first, last = versions[0], versions[-1]
    if _same_bounds(first, last):
        path = returned_range(versions, value)
        return ((path + ". Each step compares the same result with a different range.\n" if path else "")
                + "Same bounds in the first and last ranges. This quarter stays out of the revision count.")
    gap, final_gap = _distance(first, value), _distance(last, value)
    error, final_error = _midpoint_error(first, value), _midpoint_error(last, value)
    result = (f"First to last guidance · Range gap {view.exact_usd(gap)} to {view.exact_usd(final_gap)} · "
              f"Midpoint absolute error {view.exact_usd(error)} to {view.exact_usd(final_error)}. "
              "The midpoint is a calculated reference.")
    if final_gap < gap and final_error >= error:
        result += " The gap narrowed without a closer midpoint."
    if coverage := coverage_change(first, last, value):
        result += " " + coverage
    return result


def _departures(st, comparable, root, now):
    """Use only the same successfully matched rounds as the management track record."""
    if not comparable:
        return
    try:
        entries, _ = expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Personal forecasts unavailable. Check saved expectations before comparing to guidance.")
        return
    table, groups, sources = [], {}, []
    missing, unavailable, inside, inside_sources = [], [], [], []
    for versions, report in comparable:
        first = versions[0]
        matches = [e for e in entries if e.basis == first.basis and _utc_timestamp(e.saved_at) <= now
                   and report.matches(e)]
        if len(matches) != 1:
            missing.append(first.end)
            continue
        entry = matches[0]
        prior = _at_lock(versions, entry)
        if not prior or prior.withdrawn:
            unavailable.append(entry.end)
            continue
        target = Decimal(entry.usd)
        boundary = _outside_boundary(prior, target)
        if boundary is None:
            inside.append(entry.end)
            inside_sources.append((entry, prior, report))
            continue
        actual = report.figures[entry.basis]
        saved = _utc_timestamp(entry.saved_at).date()
        timing = "Before" if saved < _iso_date(entry.start) else "During"
        side = "Above" if target > boundary else "Below"
        difference, result = _error_comparison(actual, target, boundary)
        groups.setdefault((timing, side), []).append(difference)
        table.append((entry.end, saved, side, view.exact_usd(target), view.exact_usd(boundary),
                      view.exact_usd(actual), _departure_outcome(prior, target, actual), result))
        sources.append((entry, prior, report.period))
    paired = len(table) + len(inside)
    st.caption(f"{paired} of {len(comparable)} quarters paired personal estimates with guidance recorded "
               f"before lock · {len(table)} outside · {len(inside)} inside, including endpoints.")
    for label, ends in (("No matching estimate", missing), ("No guidance before lock", unavailable),
                        ("Inside guidance", inside)):
        if ends:
            st.caption(f"{label} · {', '.join(ends)}")
    if inside_sources:
        with st.expander("Did my estimates inside guidance beat the midpoint?"):
            cases = [(entry, prior, report.figures[entry.basis]) for entry, prior, report in inside_sources]
            render_inside_guidance(st, cases, "Inside guidance at lock")
            _departure_sources(st, [(e, r, q.period) for e, r, q in inside_sources], "hp-inside-compare")
    if not table:
        return
    st.markdown("**Did my estimates outside guidance come closer?**")
    headers = ("Quarter end", "Locked UTC", "Side", "My estimate", "Nearest bound", "Reported",
               "Result vs range at lock", "Absolute error")
    st.html(view._wrap(view._table("Outside guidance at lock", headers, table)))
    st.caption("The gap is the distance outside the range at lock. Revenue can land on the same side as your "
               "estimate while the nearest boundary is closer. A small sample cannot establish forecasting skill.")
    for (timing, side), results in groups.items():
        st.caption(f"{timing} the quarter · {side} guidance · {sum(d > 0 for d in results)} closer · "
                   f"{sum(d < 0 for d in results)} farther · {results.count(0)} tied")
    with st.expander("Review my reasoning and the sources for these estimates"):
        _departure_sources(st, sources, "hp-guidance-compare")


def _departure_sources(st, sources, prefix):
    for entry, prior, period in sources:
        lines = [f"{period.end} · Guidance at lock · {prior.interval}", prior.wording]
        if entry.reason:
            lines.append("Original assumption · " + entry.reason)
        if entry.alternative:
            lines.append("Alternative · " + entry.alternative)
        st.text("\n".join(lines), width="stretch")
        with st.container(horizontal=True):
            key = f"{prefix}-{prior.sec_cik}-{period.end}"
            label = "Boundary" if _outside_boundary(prior, Decimal(entry.usd)) is not None else "Guidance"
            st.link_button(f"{label} source · {prior.published}", prior.source, key=key + "-prior")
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
    outcomes = RangeOutcomes()
    withdrawn = late = updated = closer = midpoint_closer = 0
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
                start, finish = outcomes.add(first, last, value)
                width = midpoint = "—"
                change = "Single range"
                if len(versions) > 1 and _same_bounds(first, last):
                    change = returned_range(versions, value) or "Same bounds"
                elif len(versions) > 1:
                    updated += 1
                    closer += finish < start
                    difference = (Decimal(last.high) - Decimal(last.low)) - (Decimal(first.high) - Decimal(first.low))
                    width = view.exact_usd(difference, signed=True)
                    saved = _midpoint_error(first, value) - _midpoint_error(last, value)
                    midpoint_closer += saved > 0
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
        message = (f"Reported revenue landed inside the last range in {outcomes.final} of {matched} comparable quarters"
                   f" and inside the first range in {outcomes.initial} of {matched}.")
        if updated:
            message += f" Revisions reduced the gap in {closer} of {updated} revised quarters."
            message += f" Midpoint error fell in {midpoint_closer} of {updated}."
        message += " Only changes from the first to the last bounds count as revisions."
        st.caption(message + " Gaps measure dollars outside the nearest bound. Widening a range can reduce the gap.")
        outcomes.render_changes(st)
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


def render_guidance(st, issuers, profile, snapshots, inventories, checks, *, project_root, now,
                    coverage=None, incomplete=()):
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
        if profile.confirmed and rows and coverage is not None and st.checkbox(
                "When my range disagreed with guidance, what happened next?", key="hp-guide-disagreement"):
            from src.holdings_guidance_disagreements import render
            render(st, project_root, held, snapshots, inventories, checks, coverage, incomplete, rows, now)
            return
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
