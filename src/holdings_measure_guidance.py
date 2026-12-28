"""Compare dated management ranges with owner readings on exactly the same basis."""
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_store import BusinessReading, MeasureGuidance, guidance_under_lock, load_measure_guidance
from src.personal_research_list import _json


MEASURE_RULES = ("floor", "range", "ceiling")


def similar_quarter_length(entry, start, end):
    return abs((_iso_date(entry.end) - _iso_date(entry.start) - (end - start)).days) <= 14


def measure_reference(row):
    """Bind a test to one exact issuer statement and transcription, including its source and save time."""
    return sha256(_json(asdict(row))).hexdigest()


def _available(rows, key, start, end, cutoff):
    current = {}
    for row in rows:
        if (row.identity == key and row.start == start and row.end == end
                and _utc_timestamp(row.saved_at) < cutoff):
            current[row.metric] = row
    return {measure_reference(r): r for r in current.values() if not r.withdrawn}


def original_target(entry, rows):
    if entry.measure_ref:
        available = _available(rows, (entry.ticker, entry.sec_cik), entry.start, entry.end,
                               _utc_timestamp(entry.saved_at))
        return available.get(entry.measure_ref)


def measure_amount(raw, unit):
    number = format(Decimal(raw).normalize() or Decimal(0), ",f").replace("-", "−")
    if unit == "Percent":
        return number + "%"
    if unit == "Count":
        return number
    if unit == "Units in millions":
        return number + " million units"
    return number + (" million USD" if unit == "USD millions" else " USD")


def test_wording(target, rule):
    low, high = measure_amount(target.low, target.unit), measure_amount(target.high, target.unit)
    if rule == "floor":
        return f"at least {low}"
    if rule == "ceiling":
        return f"at most {high}"
    return f"exactly {low}" if low == high else f"between {low} and {high}, inclusive"


def draft_targets(st, root, key, start, end, cutoff):
    rows, _ = guidance_history(st, root)
    return _available(rows or (), key, str(start), str(end), cutoff)


def select_test(st, targets, form):
    if not targets:
        return "", ""
    options = {(ref, rule): f"{row.metric} · {test_wording(row, rule)} · {row.published}"
               for ref, row in targets.items() for rule in MEASURE_RULES}
    selected = st.selectbox("Operating test for my assumption", [None, *options],
                            format_func=lambda choice: options[choice] if choice else "No operating test",
                            key=f"{form}-operating-" + sha256(_json(list(targets))).hexdigest()[:16],
                            help="Optional. Choose one condition the business would need to meet. "
                                 "Preview the assumption and target before saving. Linked estimates require "
                                 "version 6 support to reopen.")
    return selected or ("", "")


def render_test(st, entry, rows, *, preview=False):
    target = original_target(entry, rows)
    if not target:
        st.caption("Original operating target unavailable. Check the saved guidance for this quarter.")
        return
    title = "Proposed operating test" if preview else "My locked operating test"
    st.text(f"{title} · {target.metric} · {test_wording(target, entry.measure_rule)}\n"
            f"{target.timing} · {target.definition}\n{target.excerpt}", width="stretch")
    if not preview:
        token = sha256(_json(entry.identity_fields())).hexdigest()[:24]
        st.link_button(f"Original target source · {target.published}", target.source, key="hp-locked-target-" + token)


def _outcome(version, reading):
    if version.withdrawn:
        return "—"
    low, high, value = map(Decimal, (version.low, version.high, reading.amount))
    if low <= value <= high:
        return "Matched" if low == high else "Within range"
    unit = " pp" if reading.unit == "Percent" else ""
    difference = low - value if value < low else value - high
    return f"{difference.normalize():f}{unit} " + ("below" if value < low else "above")


@dataclass(frozen=True)
class Comparison:
    versions: tuple[MeasureGuidance, ...]
    reading: BusinessReading | None

    @property
    def retrospective(self):
        last = self.versions[-1]
        return _utc_timestamp(last.saved_at).date() >= _iso_date(last.end)

    @property
    def interrupted(self):
        return any(v.withdrawn for v in self.versions)

    @property
    def status(self):
        labels = []
        if self.versions[-1].withdrawn:
            labels.append("Withdrawn")
        elif self.interrupted:
            labels.append("Reissued")
        if self.retrospective:
            labels.append("Retrospective")
        return " · ".join(labels) or "Before close"

    @property
    def problem(self):
        if not self.reading:
            return "Awaiting reading"
        first = self.versions[0]
        if first.start != self.reading.start:
            return "Dates differ"
        if first.series != self.reading.series:
            return "Basis changed"
        return ""

    @property
    def results(self):
        if self.problem or self.versions[-1].withdrawn:
            return ()
        return tuple(_outcome(v, self.reading) for v in self.versions)


@dataclass(frozen=True)
class ExecutionReview(Comparison):
    """Only the scorecard carries this context. Comparison is part of saved forecast receipts."""
    previous: BusinessReading | None


def comparison_history(guidance, readings, key, now, period=None):
    """Keep earlier transcriptions separate. Only the latest can supply the current result."""
    history = {}
    for r in readings:
        if r.identity == key and (now is None or _utc_timestamp(r.saved_at) <= now):
            history.setdefault((r.metric, r.end), []).append(r)
    groups = {}
    for row in guidance:
        if row.identity != key or (now is not None and _utc_timestamp(row.saved_at) > now):
            continue
        if period and (row.start, row.end) != (period.start, period.end):
            continue
        groups.setdefault((row.metric, row.end), []).append(row)
    for group, versions in sorted(groups.items(), key=lambda item: item[0][1], reverse=True):
        saved = history.get(group, ())
        yield Comparison(tuple(versions), saved[-1] if saved else None), tuple(saved[:-1])


def comparisons(guidance, readings, key, now, period=None):
    return [ExecutionReview(review.versions, review.reading, earlier[-1] if earlier else None)
            for review, earlier in comparison_history(guidance, readings, key, now, period)]


def guidance_history(st, root):
    try:
        return load_measure_guidance(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify operating guidance. Your quarterly readings remain separate.")
        return None, None


def _preview(entry, rows):
    locked = _utc_timestamp(entry.saved_at)
    key = entry.ticker, entry.sec_cik
    matched = tuple(r for r in rows if r.identity == key and (r.start, r.end) == (entry.start, entry.end)
                    and _utc_timestamp(r.saved_at) < locked)
    scope = key, entry.start, entry.end, matched
    return matched, sha256(repr(scope).encode()).hexdigest()


def preview_still_matches(fd, entry, receipt):
    try:
        rows = guidance_under_lock(fd)
        return (receipt == _preview(entry, rows)[1]
                and (not entry.measure_ref or original_target(entry, rows) is not None))
    except (ValueError, OSError, RecursionError):
        return False


def render_preview(st, root, draft):
    rows, _ = guidance_history(st, root)
    if rows is None:
        st.caption("Check the operating guidance history and preview again before saving.")
        return "unverified"
    matched, receipt = _preview(draft, rows)
    if not matched:
        return receipt
    by_measure = {}
    for version in matched:
        by_measure.setdefault(version.metric, []).append(version)
    table = [(name, records[0].unit, records[0].timing, records[0].interval, records[-1].interval,
              records[-1].published) for name, records in by_measure.items()]
    columns = ("Measure", "Unit", "Timing", "First target", "Latest target", "Published")
    st.markdown("**Operating guidance for this quarter**")
    st.html(view._wrap(view._table("Operating guidance at preview", columns, table)))
    if draft.measure_ref:
        st.text(f"My assumption · {draft.reason}", width="stretch")
        render_test(st, draft, matched, preview=True)
    st.caption("These are your transcriptions. Only a test you select and save is linked to the forecast. "
               "The test leaves the dollar estimate unchanged.")
    with st.expander("Check the operating targets before locking"):
        for index, row in enumerate(matched):
            _source(st, row, f"Guidance · {row.interval}", f"hp-draft-measure-{receipt}-{index}")
    return receipt


def _difference(amount, unit, *, signed=False):
    suffix = " pp" if unit == "Percent" else ""
    sign = "+" if signed and amount > 0 else ""
    return sign + format(amount.normalize() or Decimal(0), "f").replace("-", "−") + suffix


def _execution_hold(review, closed):
    first, reference = review.versions[0], closed[0].versions[0]
    if review.interrupted or review.retrospective:
        return review.status
    if first.series != reference.series:
        return "Basis changed"
    if any(r is not review and r.versions[0].start <= first.end and first.start <= r.versions[0].end
           for r in closed):
        return "Overlapping dates"
    if not similar_quarter_length(first, _iso_date(reference.start), _iso_date(reference.end)):
        return "Length differs by more than 14 days"
    return review.problem


def _side(version, value):
    return "Below" if value < Decimal(version.low) else "Above" if value > Decimal(version.high) else ""


def _repeat_direction(pair, index):
    sides = [_side(review.versions[index], Decimal(review.reading.amount)) for review in pair]
    return (sides[0] if sides[0] == sides[1] else ""), sides.count("")


def _pattern_correction(st, pair, prior_sources):
    """Reconstruct just before the latest reading was saved, leaving the other quarter fixed."""
    edited, other = sorted(pair, key=lambda r: _utc_timestamp(r.reading.saved_at), reverse=True)
    previous = _comparable_previous(edited)
    when = _utc_timestamp(edited.reading.saved_at)
    if not previous or any(_utc_timestamp(r.saved_at) >= when
                           for r in (other.reading, other.versions[-1], edited.versions[-1])):
        return False

    def label(direction):
        return f"Both {direction.lower()}" if direction else "No repeated miss"

    earlier = (Comparison(edited.versions, previous), other)
    differences = []
    for heading, index in (("First targets", 0), ("Latest targets", -1)):
        before, _ = _repeat_direction(earlier, index)
        after, _ = _repeat_direction(pair, index)
        if before != after:
            differences.append((heading, f"{label(before)} → {label(after)}"))
    if not differences:
        return False
    if len(differences) == 2 and differences[0][1] == differences[1][1]:
        differences = [("First and latest targets", differences[0][1])]
    lines = [f"{heading} · {change}" for heading, change in differences]
    st.text(f"Two-quarter comparison changed · {edited.reading.metric} · {pair[1].reading.end} and {pair[0].reading.end}"
            f"\nCorrected {edited.reading.end} · {measure_amount(previous.amount, previous.unit)} → "
            f"{measure_amount(edited.reading.amount, edited.reading.unit)}\n" + "\n".join(lines), width="stretch")
    if prior_sources:
        token = sha256(repr(edited).encode()).hexdigest()[:24]
        with st.expander(f"Check the previous reading for {edited.reading.metric} · {edited.reading.end}"):
            _source(st, previous, "Previous reading", "hp-pattern-before-" + token)
    return True


def render_execution_pattern(st, closed, *, prior_sources=False):
    """Only the newest two adjacent periods of one issuer and measure can establish a repeat."""
    pair = closed[:2]
    if len(pair) != 2 or any(_execution_hold(r, closed) for r in pair):
        return
    current, prior = (r.versions[0] for r in pair)
    if current.identity != prior.identity or (_iso_date(current.start) - _iso_date(prior.end)).days != 1:
        return
    first, original_hits = _repeat_direction(pair, 0)
    last, latest_hits = _repeat_direction(pair, -1)
    changed = _pattern_correction(st, pair, prior_sources)
    if not first and not last:
        if not changed:
            return
        detail = ""
    elif first == last:
        detail = f"{first} the first and latest targets in both quarters."
    else:
        original = (f"{first} the first targets in both quarters." if first
                    else f"First targets included {original_hits} of 2 readings.")
        latest = (f"{last} the latest targets in both quarters." if last
                  else f"Latest targets included {latest_hits} of 2 readings.")
        detail = f"{original} {latest}"
    if detail:
        st.text(f"{current.metric} · {prior.end} and {current.end}\n{detail}", width="stretch")
        st.caption("Uses your latest readings. Check what a higher or lower value means for this measure.")
    if prior_sources:
        previous = pair[1]
        token = "hp-previous-measure-" + sha256(repr(previous).encode()).hexdigest()[:24]
        with st.expander("Check the preceding quarter’s private sources"):
            for i, row in enumerate(previous.versions):
                _source(st, row, f"Guidance {i + 1} · {row.interval}", f"{token}-{i}")
            _source(st, previous.reading, f"My reading · {previous.reading.amount}", token + "-actual")


def _comparable_previous(review):
    """Never look past a definition change for an older matching value."""
    prior, latest = review.previous, review.reading
    if (prior and latest and prior.series == latest.series and prior.identity == latest.identity
            and (prior.start, prior.end) == (latest.start, latest.end)
            and _utc_timestamp(prior.saved_at) < _utc_timestamp(latest.saved_at)):
        return prior
    return None


def _reading_changes(st, closed):
    from src.holdings_guidance import _midpoint_error, _same_bounds

    rows, sources = [], []
    for review in closed[:4]:
        previous = _comparable_previous(review)
        if not previous or _execution_hold(review, closed):
            continue
        first, last = review.versions[0], review.versions[-1]
        outcomes = []
        for reading in (previous, review.reading):
            value = Decimal(reading.amount)
            saved = _midpoint_error(first, value) - _midpoint_error(last, value)
            effect = "Same bounds" if _same_bounds(first, last) else (
                "Closer" if saved > 0 else "Farther" if saved < 0 else "Tied")
            outcomes.append((_side(first, value), _side(last, value), effect))
        if outcomes[0] == outcomes[1]:
            continue
        for label, reading, outcome in zip(("Previous", "Latest"), (previous, review.reading), outcomes, strict=True):
            rows.append((first.end, label, measure_amount(reading.amount, reading.unit),
                         _outcome(first, reading), _outcome(last, reading), outcome[2]))
            sources.append((label, reading))
    if not rows:
        return
    with st.expander("How did corrected readings change the guidance comparison?"):
        columns = ("Quarter end", "Reading", "Value", "vs first range", "vs latest range", "Revised midpoint")
        st.html(view._wrap(view._table("Guidance outcomes after reading corrections", columns, rows)))
        st.caption("Both readings use the same first and latest targets. Closer means the revised midpoint "
                   "had a smaller absolute error. Only the latest reading counts in the track record.")
        for index, (label, reading) in enumerate(sources):
            _source(st, reading, f"{label} reading · {reading.end}", f"hp-guidance-correction-{index}")


def render_track_record(st, reviews, now):
    """Use the latest four closed target periods, including any that cannot be evaluated."""
    from src.holdings_guidance import RangeOutcomes, _midpoint_error, _same_bounds, returned_range

    closed = [r for r in reviews if _iso_date(r.versions[0].end) < now.date()]
    _reading_changes(st, closed)
    if len(closed) < 2:
        return
    render_execution_pattern(st, closed)
    reference = closed[0].versions[0]
    matched = revised = closer = 0
    outcomes = RangeOutcomes()
    table = []
    for review in closed[:4]:
        first, last = review.versions[0], review.versions[-1]
        problem = _execution_hold(review, closed)
        if problem:
            table.append((first.end, "—", "—", "—", problem))
            continue
        value = Decimal(review.reading.amount)
        matched += 1
        start, finish = outcomes.add(first, last, value)
        before = _midpoint_error(first, value)
        after = _midpoint_error(last, value)
        width = (Decimal(last.high) - Decimal(last.low)) - (Decimal(first.high) - Decimal(first.low))
        if _same_bounds(first, last):
            label = ("Single target" if len(review.versions) == 1
                     else returned_range(review.versions, value) or "Same bounds")
        else:
            revised += 1
            closer += after < before
            if after < before:
                label = "Closer midpoint"
            elif width > 0 and finish < start:
                label = "Wider without a closer midpoint"
            else:
                label = "Same midpoint error" if after == before else "Farther midpoint"
        table.append((first.end, _difference(width, first.unit, signed=True), _difference(before, first.unit),
                      _difference(after, first.unit), label))
    with st.expander("Did the revised operating targets get closer?"):
        st.text(f"{reference.metric} · {reference.unit} · {reference.timing}\n{reference.definition}", width="stretch")
        summary = f"{matched} of {len(table)} comparable quarters with guidance"
        if matched:
            summary += f" · {outcomes.initial} in the first range · {outcomes.final} in the latest range"
        st.caption(summary)
        outcomes.render_changes(st)
        if revised:
            st.caption(f"The midpoint moved closer to your reading in {closer} of {revised} revised quarters.")
        columns = ("Quarter end", "Width change", "First midpoint error", "Latest midpoint error", "Comparison")
        st.html(view._wrap(view._table("Operating guidance across quarters", columns, table)))
        st.caption("Latest four closed quarters with guidance for this measure. The newest closed period sets "
                   "the definition. Errors are absolute distances from calculated midpoints. A wider range "
                   "can include the result without a closer midpoint. Only changed bounds count as revisions.")


def _lock_context(st, reviews, figures):
    table, sources = [], []
    tied = False
    for figure in figures:
        entry = figure.entry
        locked = _utc_timestamp(entry.saved_at)
        for review in reviews:
            first = review.versions[0]
            if ((entry.ticker, entry.sec_cik) != first.identity
                    or (entry.start, entry.end) != (first.start, first.end)):
                continue
            tied |= any(_utc_timestamp(v.saved_at) == locked for v in review.versions)
            prior = next((v for v in reversed(review.versions) if _utc_timestamp(v.saved_at) < locked), None)
            interval, saved, result = "No earlier entry", "—", "—"
            if prior:
                sources.append(prior)
                interval = prior.interval
                saved = f"{_utc_timestamp(prior.saved_at):%Y-%m-%d %H:%M:%S}"
                if not prior.withdrawn:
                    result = review.problem or _outcome(prior, review.reading)
            current = review.reading.amount if not review.problem else "—"
            table.append((figure.label, f"{locked:%Y-%m-%d %H:%M:%S}", first.metric, first.unit,
                          saved, interval, current, result))
    if not table:
        return
    with st.expander("Which operating guidance was on file when I locked my estimates?"):
        st.caption("Only the latest version saved strictly before each lock qualifies, even if a later entry "
                   "has an earlier publication date. The last column uses your current reading. Availability "
                   "does not show whether you used a range or whether it explains the forecast error.")
        if tied:
            st.caption("Guidance saved at the same instant as a lock is excluded from that lock’s comparison.")
        columns = ("Estimate", "Locked UTC", "Measure", "Unit", "Recorded UTC", "Range before lock",
                   "Current reading", "Reading vs range")
        st.html(view._wrap(view._table("Operating guidance before lock", columns, table)))
        for version in dict.fromkeys(sources):
            st.text(f"{version.metric} · {version.interval} · {version.unit} · {version.timing}\n"
                    f"{version.definition}\n{version.excerpt}", width="stretch")
            token = sha256(repr(version).encode()).hexdigest()[:24]
            st.link_button(f"Pre-lock source · {version.published} · Recorded {version.saved_at}", version.source,
                           key="hp-measure-lock-" + token)


def render_comparisons(st, reviews, *, screen, figures=(), closed=None):
    if not reviews:
        return
    from src.holdings_guidance import returned_range

    table, labels, has_path = [], [], False
    for review in reviews:
        first, last = review.versions[0], review.versions[-1]
        results = review.results
        reading = review.problem or review.reading.amount
        labels.append(f"{first.metric} · {first.end}")
        status = review.status
        if results and len(review.versions) >= 3:
            window = closed.get(first.metric, ()) if closed is not None else reviews
            if review in window and not _execution_hold(review, window):
                if path := returned_range(review.versions, Decimal(reading)):
                    status = path
                    has_path = True
        table.append((first.metric, first.end, first.unit, first.interval, last.interval, reading,
                      results[0] if results else "—", results[-1] if results else "—", status))
    st.markdown("**Operating guidance and readings**")
    columns = ("Measure", "Quarter end", "Unit", "First range", "Latest range", "My reading",
               "vs first", "vs latest", "Guidance history")
    st.html(view._wrap(view._table("Operating guidance and readings", columns, table)))
    st.caption("Both sides are your private transcriptions. Ranges include both endpoints. Percent differences "
               "use percentage points (pp). Entries saved on or after quarter end are retrospective. "
               "These comparisons cannot verify reported amounts or settle a forecast.")
    if has_path:
        st.caption("Each arrow compares the same reading with the next changed range. "
                   "Matching first and last ranges stay out of the net revision count.")
    if figures:
        _lock_context(st, reviews, figures)
    token = sha256(repr(reviews).encode()).hexdigest()[:24]
    scope = f"hp-measure-sources-{screen}-{token}"
    with st.expander("Inspect the guidance, revisions and reading"):
        index = st.selectbox("Measure and period", range(len(reviews)), format_func=labels.__getitem__, key=scope)
        review = reviews[index]
        results = review.results
        for i, row in enumerate(review.versions):
            timing = "Retrospective" if _utc_timestamp(row.saved_at).date() >= _iso_date(row.end) else "Before close"
            label = f"Guidance {i + 1} · {row.interval} · {timing}"
            if results:
                label += f" · {results[i]}"
            _source(st, row, label, f"{scope}-{index}-{i}")
        if review.reading:
            _source(st, review.reading, f"My reading · {review.reading.amount}", f"{scope}-{index}-actual")


def _source(st, row, label, key):
    st.text(f"{label}\n{row.metric} · {row.start} to {row.end} · {row.unit} · {row.timing}\n"
            f"{row.definition}\n{row.excerpt}", width="stretch")
    st.caption(f"Published {row.published} · Saved {row.saved_at}")
    st.link_button(f"Inspect {row.ticker} source · {row.published}", row.source, key=key)
