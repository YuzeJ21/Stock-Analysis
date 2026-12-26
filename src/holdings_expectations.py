"""Private, prospective owner expectations. No estimate feed, consensus or trading inputs."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
import fcntl
from hashlib import sha256
import os
import re

from src import holdings_review as view
from src.company_operating_metrics import _same_year_interval
from src.company_research_notes import CompanyNotesScope, load_company_notes, valid_notes_cik
from src.company_sec_online_preview import REVENUE_LABELS, _iso_date, _utc_timestamp
from src.holdings_fundamentals import _inventory, _link, _source_retained
from src.holdings_profile import _profile, positions_enabled
from src.online_filing_context import same_filing_metadata
from src.online_research_context_store import _validate_snapshot
from src.personal_refresh_store import _file_revision
from src.personal_research_list import _json, _list_directory, _publish_private_file, _read_list
from src.reported_earnings import _qualified_fields
from src.research_thesis_journal import _parse_timestamp
from src.sec_association_receipt import _json_object
from src.sec_research_review import _ticker
from src.verified_workbench_evidence import FilingPeriod, _PERIOD_DAYS, _verified_periods


_FILE = "local.holding-expectations.json"
_SCHEMA = "holding-expectations-v1"
_WITH_REASONS = "holding-expectations-v2"
_WITH_RANGES = "holding-expectations-v3"
_USD = re.compile(r"-?[0-9]{1,16}(?:\.[0-9]{1,2})?")
_LIMIT = 1024 * 1024
_BAD = "Cannot verify private expectations"
_INCOME = {"NetIncomeLoss": "Net income", "ProfitLoss": "Profit or loss including noncontrolling interests"}
_BASES = {**_INCOME, "Revenues": "Revenue", **{k: v for k, v in REVENUE_LABELS.items() if k != "SalesRevenueGoodsNet"}}


def _now():
    return datetime.now(timezone.utc)


def _valid_range(low, estimate, high):
    if low == high == "":
        return True
    return (all(isinstance(s, str) and _USD.fullmatch(s) for s in (low, high))
            and Decimal(low) < Decimal(high) and Decimal(low) <= Decimal(estimate) <= Decimal(high))


@dataclass(frozen=True)
class Expectation:
    kind = "quarterly"
    currency = "USD"

    ticker: str
    sec_cik: str
    start: str
    end: str
    basis: str
    usd: str
    saved_at: str
    reason: str = ""
    alternative: str = ""
    thesis_ref: str = ""
    low_usd: str = ""
    high_usd: str = ""

    def __post_init__(self):
        start, end, saved = _iso_date(self.start), _iso_date(self.end), _utc_timestamp(self.saved_at)
        low, high = _PERIOD_DAYS["quarterly"]
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik)
                or not start or not end or not saved or saved.date() >= end
                or not low <= (end - start).days <= high or self.basis not in _BASES
                or not isinstance(self.usd, str) or not _USD.fullmatch(self.usd)
                or not _valid_range(self.low_usd, self.usd, self.high_usd)):
            raise ValueError(_BAD)
        for text in (self.reason, self.alternative):
            if not isinstance(text, str) or len(text) > 320 or text.strip() != text or not text.isprintable():
                raise ValueError(_BAD)
        if not isinstance(self.thesis_ref, str) or not re.fullmatch(r"(?:[0-9a-f]{64})?", self.thesis_ref):
            raise ValueError(_BAD)

    @property
    def has_context(self):
        return bool(self.reason or self.alternative or self.thesis_ref)

    def identity_fields(self):
        """Keep earlier assessment IDs stable when reading a history with newer bounded estimates."""
        item = asdict(self)
        if not self.low_usd:
            item.pop("low_usd")
            item.pop("high_usd")
        return item

    @property
    def range_label(self):
        if not self.low_usd:
            return ""
        return f"My range · USD {Decimal(self.low_usd):,f} to {Decimal(self.high_usd):,f}"

    def range_distance(self, reported):
        """Signed USD to the closest boundary, or zero anywhere inside the closed interval."""
        low, high = Decimal(self.low_usd), Decimal(self.high_usd)
        return reported - min(high, max(low, reported))

    def range_result(self, reported):
        if not self.low_usd:
            return ""
        distance = self.range_distance(reported)
        if distance < 0:
            return f"USD {-distance:,f} below my range"
        if distance > 0:
            return f"USD {distance:,f} above my range"
        return "Within my range"


def _packet(rows):
    """Keep bare estimates in their original format, including in a mixed history."""
    entries = []
    for row in rows:
        item = row.identity_fields()
        if not row.has_context:
            for field in ("reason", "alternative", "thesis_ref"):
                item.pop(field)
        entries.append(item)
    schema = _WITH_REASONS if any(row.has_context for row in rows) else _SCHEMA
    return dict(schema=_WITH_RANGES if any(row.low_usd for row in rows) else schema, entries=entries)


def _theses(root, key):
    """A journal revision belongs to the exact local issuer. Do not copy note content into estimates."""
    notes = load_company_notes(CompanyNotesScope("local", *key), project_root=root)
    return {sha256(_json([key, asdict(t)])).hexdigest(): t for t in notes.journal if t.entry_type == "thesis"}


def _current_thesis(root, key, cutoff):
    # The append-only journal validates that each revision supersedes the previous one.
    latest = next(reversed(_theses(root, key).items()), None)
    if latest and _parse_timestamp("recorded_at", latest[1].recorded_at) <= cutoff:
        return latest
    return "", None


def render_estimate_context(st, entry, project_root, cache):
    """Display only context the owner explicitly locked, never the most recent thesis by default."""
    lines = []
    linked = None
    if entry.reason:
        lines.append("My assumption · " + entry.reason)
    if entry.alternative:
        lines.append("Alternative explanation · " + entry.alternative)
    if entry.thesis_ref:
        key = entry.ticker, entry.sec_cik
        if key not in cache:
            try:
                cache[key] = _theses(project_root, key)
            except (ValueError, OSError, RecursionError):
                cache[key] = {}
        thesis = cache[key].get(entry.thesis_ref)
        if thesis and _parse_timestamp("recorded_at", thesis.recorded_at) <= _utc_timestamp(entry.saved_at):
            linked = thesis
            lines.append(f"Linked thesis · {thesis.recorded_at} · {thesis.summary}")
        else:
            lines.append("Linked thesis unavailable. Check the original revision in Notes.")
    if lines:
        st.text("\n".join(lines), width="stretch")
    else:
        st.caption("No reasoning or thesis was linked when this estimate was saved.")
    return linked


def _validate(rows, now):
    seen = set()
    previous = None
    for row in rows:
        when = _utc_timestamp(row.saved_at)
        key = row.sec_cik, row.end, row.basis in _INCOME
        if when > now or (previous and previous > when) or key in seen:
            raise ValueError(_BAD)
        seen.add(key)
        previous = when


def _read(fd):
    revision = _file_revision(fd, _FILE, _LIMIT)
    if revision is None:
        return (), None
    with os.fdopen(os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != revision:
            raise ValueError(_BAD)
        raw = stream.read(_LIMIT + 1)
    packet = _json_object(raw, _BAD)
    if (len(raw) != info.st_size or packet.pop("sha256", None) != sha256(_json(packet)).hexdigest()
            or set(packet) != {"schema", "entries"} or packet["schema"] not in (_SCHEMA, _WITH_REASONS, _WITH_RANGES)
            or not isinstance(packet["entries"], list) or not packet["entries"]):
        raise ValueError(_BAD)
    try:
        rows = tuple(Expectation(**entry) for entry in packet["entries"])
    except TypeError as exc:
        raise ValueError(_BAD) from exc
    if packet != _packet(rows):
        raise ValueError(_BAD)
    _validate(rows, _now())
    return rows, revision


def expectations(root):
    """Read and validate the complete append-only record, including former holdings."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd)


def _save(root, identities, revision, key, start, end, basis, usd, *, reason="", alternative="", thesis_ref="",
          low_usd="", high_usd=""):
    if not positions_enabled("local") or key not in identities:
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        sheet = _profile(fd, _read_list(fd, "local"))
        rows, actual = _read(fd)
        if (sheet.unmatched or tuple(p.identity for p in sheet.positions) != identities or actual != revision):
            raise ValueError(_BAD)
        now = _now()
        row = Expectation(*key, start, end, basis, usd, now.isoformat(), reason, alternative, thesis_ref,
                          low_usd, high_usd)
        if thesis_ref and _current_thesis(root, key, now)[0] != thesis_ref:
            raise ValueError(_BAD)
        if any(r.sec_cik == row.sec_cik and r.end == row.end and r.start != row.start for r in rows):
            raise ValueError(_BAD)
        updated = (*rows, row)
        _validate(updated, now)
        packet = _packet(updated)
        raw = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest())) + b"\n"
        if len(raw) > _LIMIT:
            raise ValueError(_BAD)
        _publish_private_file(fd, _FILE, raw)
        return updated


@dataclass(frozen=True)
class ReportedQuarter:
    identity: tuple[str, str]
    period: FilingPeriod
    accepted_at: datetime
    figures: dict[str, Decimal]

    def matches(self, entry):
        return (self.identity == (entry.ticker, entry.sec_cik)
                and (self.period.start, self.period.end) == (entry.start, entry.end)
                and entry.basis in self.figures)

    def difference(self, entry):
        if not self.matches(entry):
            raise ValueError(_BAD)
        target, value = Decimal(entry.usd), self.figures[entry.basis]
        delta = value - target
        percent = f" ({delta / target:+.2%})" if target > 0 else ""
        return f"Reported USD {value:,f} · Difference {delta:+,f}{percent}"


def _reported_figures(context, quarter):
    revenue = quarter.facts.get("revenue")
    if not revenue or revenue.definition[0] != "us-gaap":
        return {}
    figures = {}
    concept = revenue.definition[1]
    if concept in _BASES and concept not in _INCOME:
        figures[concept] = Decimal(str(revenue.value))
    receipts = [item for item in context["source_receipts"] if isinstance(item, Mapping)
                and item.get("source") == "companyfacts_identity"]
    if len(receipts) != 1:
        return figures
    source = dict(period_start=quarter.start, period_end=quarter.end, filed=quarter.filed,
                  accession=quarter.accession, form=quarter.form)
    observations = context["business_trend"].get("reported_earnings") or {}
    fields = _qualified_fields(observations.get("quarterly:" + quarter.end), source, receipts[0],
                               context["ticker"], context["sec_cik"])
    income = fields.get("net_income")
    if income and income["concept"] in _INCOME:
        figures[income["concept"]] = Decimal(str(income["value"]))
    return figures


def _direct_quarter(issuer, snapshot, inventory, cutoff, end=None):
    """Return the requested direct quarter, or the latest only when no date was supplied."""
    pending = "No matching direct 10-Q in saved statements. Refresh in Workbench."
    checked = _inventory(issuer, inventory, cutoff)
    if inventory is not None and not checked:
        return None, "Filing check could not be verified."
    if snapshot is None:
        return None, pending
    try:
        scope = dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik, profile_key="local")
        context = _validate_snapshot(snapshot, scope=scope)["context"]
        observed = _utc_timestamp(context["observed_at"])
        if not observed or observed > cutoff:
            raise ValueError(_BAD)
        saved = context["filing_inventory"]
        latest = end is None
        if latest:
            anchor = saved["latest"]["quarterly"]
            current = checked["latest"]["quarterly"] if checked else anchor
            if not anchor or not current or not same_filing_metadata(anchor, current):
                return None, "Latest filing changed or incomplete. Refresh statements."
            end = anchor["period_end"]
        if any(r["period_end"] == end and r["amendment"] for packet in (saved, checked) if packet
               for r in packet["periods"]["quarterly"]):
            return None, "10-Q amendment requires review."
        filings = [r for r in saved["periods"]["quarterly"] if r["period_end"] == end]
        history = _verified_periods(context, as_of=observed, current_only=False)
        matches = [q for q in history if q.kind == "quarterly" and q.end == end]
        if len(filings) != 1 or len(matches) != 1:
            return None, pending
        q = matches[0]
        accepted = _utc_timestamp(filings[0]["accepted_at"])
        if (q.form != "10-Q" or q.currency != "USD" or q.accession != filings[0]["accession"]
                or not end < q.filed <= q.observed_at[:10] or not _iso_date(end) < accepted.date()
                or (latest and q not in _verified_periods(context, as_of=observed, current_only=True))):
            return None, pending
        if not _source_retained(q, saved, checked or saved):
            return None, "Filing changed or incomplete. Refresh statements."
        return ReportedQuarter((issuer.ticker, issuer.sec_cik), q, accepted, _reported_figures(context, q)), ""
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None, "Saved statements could not be verified."


def prior_year_estimate_basis(issuer, entries, snapshot, inventory, now):
    """Find one comparable direct quarter, filed before these personal estimates were locked."""
    if not entries or not inventory or not snapshot:
        return None
    first = entries[0]
    if any((e.ticker, e.sec_cik, e.start, e.end) != (issuer.ticker, issuer.sec_cik, first.start, first.end)
           or _utc_timestamp(e.saved_at) > now for e in entries):
        return None
    checked = _inventory(issuer, inventory, now)
    if not checked:
        return None
    end = _iso_date(first.end)
    candidates = {r["period_end"] for r in checked["periods"]["quarterly"]
                  if 350 <= (end - _iso_date(r["period_end"])).days <= 380}
    if len(candidates) != 1:
        return None
    prior, _ = _direct_quarter(issuer, snapshot, checked, now, candidates.pop())
    if (prior and _same_year_interval(prior.period, first)
            and all(prior.accepted_at < _utc_timestamp(e.saved_at) for e in entries)
            and any(e.basis in prior.figures for e in entries)):
        return prior
    return None


def render_event_estimates(st, issuer, end, entries, snapshot, inventory, now, *, upcoming):
    target = issuer.ticker, issuer.sec_cik, end
    matched = [e for e in entries if (e.ticker, e.sec_cik, e.end) == target and _utc_timestamp(e.saved_at) <= now]
    if not matched:
        return
    if upcoming:
        if len({e.start for e in matched}) != 1:
            st.caption(f"{issuer.ticker} · Check conflicting start dates for {end} in Financials.")
        else:
            _preview(st, issuer, matched, snapshot, inventory, now)
    st.button(f"Review {issuer.ticker} estimates for {end}", key="hp-event-estimates-" + issuer.sec_cik,
              on_click=st.session_state.update, args=({"hp-section": "Financials", "hp-expectation-focus": target},))


def _preview(st, issuer, matched, snapshot, inventory, now):
    prior = prior_year_estimate_basis(issuer, matched, snapshot, inventory, now)
    rows = []
    for entry in matched:
        expected = Decimal(entry.usd)
        previous = prior.figures.get(entry.basis) if prior else None
        amount, change = "—", "—"
        if previous is not None:
            amount = f"{previous:,f}"
            delta = expected - previous
            change = f"{delta:+,f}" + (f" ({delta / previous:+.2%})" if previous > 0 else "")
        estimate = f"{expected:,f}" + (f" · {entry.range_label}" if entry.low_usd else "")
        rows.append((_BASES[entry.basis], estimate, _utc_timestamp(entry.saved_at).date(), amount, change))
    title = f"My estimates for {issuer.ticker} · {matched[0].start} to {matched[0].end}"
    st.markdown(f"**{title}**")
    st.html(view._wrap(view._table(title, ("Figure", "My USD estimate", "Locked UTC", "Prior year · USD",
                                          "Implied change · USD"), rows)))
    st.caption("Personal estimates only. Changes use the same US GAAP figure in a comparable prior-year "
               "10-Q filed before the estimate was locked. A dash means no verified match.")
    if prior:
        q = prior.period
        st.link_button(f"{issuer.ticker} · 10-Q for {q.start} to {q.end} · Filed {q.filed}", q.source_url,
                       key="hp-event-prior-" + issuer.sec_cik)


def _assessment(entry, issuer, snapshot, inventory, cutoff, *, incomplete=False, quarters=None):
    """Use the same evidence for the dated comparison and its signed USD error."""
    if (entry.ticker, entry.sec_cik) != (issuer.ticker, issuer.sec_cik) or _utc_timestamp(entry.saved_at) > cutoff:
        return "Expectation outside this issuer or review date.", None
    if _iso_date(entry.end) >= cutoff.date():
        return "Waiting for the quarter to close.", None
    if incomplete:
        return "Refresh filings before comparing this estimate. The latest filing check is incomplete.", None
    # Revenue and income from the same quarter share one check within a single render.
    if quarters is None:
        quarters = {}
    key = entry.ticker, entry.sec_cik, entry.end
    if key not in quarters:
        quarters[key] = _direct_quarter(issuer, snapshot, inventory, cutoff, entry.end)
    result, reason = quarters[key]
    if not result:
        return reason, None
    q = result.period
    source = _link(q.source_url, f"10-Q filed {q.filed}")
    if not result.matches(entry):
        return f"No matching dates and US GAAP figure in {source}.", None
    detail = f"{result.difference(entry)} · {source} · Observed {q.observed_at[:10]}"
    if entry.low_usd:
        detail += " · " + entry.range_result(result.figures[entry.basis])
    return detail, result.figures[entry.basis] - Decimal(entry.usd)


def _comparison(entry, issuer, snapshot, inventory, today):
    cutoff = min(_now(), datetime.combine(today, time.max, tzinfo=timezone.utc))
    return _assessment(entry, issuer, snapshot, inventory, cutoff)[0]


@dataclass(frozen=True)
class MatchedEstimate:
    entry: Expectation
    reported: Decimal

    @property
    def basis(self):
        return self.entry.basis

    @property
    def locked(self):
        return self.entry.saved_at[:10]

    @property
    def target(self):
        return Decimal(self.entry.usd)

    @property
    def label(self):
        return _BASES[self.basis]

    @property
    def difference(self):
        return self.reported - self.target


@dataclass(frozen=True)
class IncomeBridge:
    income: MatchedEstimate
    estimated_margin: Decimal
    reported_margin: Decimal
    revenue_effect: Decimal
    margin_effect: Decimal
    revenue_difference: Decimal


@dataclass(frozen=True)
class ExpectationReview:
    end: str
    lines: tuple[str, ...] = ()
    source_label: str = ""
    source_url: str = ""
    gap: str = ""
    accepted_at: datetime | None = None
    figures: tuple[MatchedEstimate, ...] = ()

    def income_bridge(self):
        """Attribute the signed income gap using the margin implied by this quarter's locked pair."""
        if len(self.figures) != 2 or self.gap:
            return None
        sales, income = sorted(self.figures, key=lambda figure: figure.basis in _INCOME)
        if (sales.basis in _INCOME or income.basis not in _INCOME
                or sales.target <= 0 or sales.reported <= 0):
            return None
        with localcontext() as context:
            context.prec = 60
            # Round only the first component. Assign rounding to the remainder so the displayed dollars add up.
            revenue_effect = round(sales.difference * income.target / sales.target, 2)
            return IncomeBridge(income, 100 * income.target / sales.target, 100 * income.reported / sales.reported,
                                revenue_effect, income.difference - revenue_effect, sales.difference)


def expectation_review(issuer, entries, snapshot, inventory, *, now, baseline, incomplete):
    """Only the latest closed estimate period can prompt. Refresh time never reopens a review."""
    key = issuer.ticker, issuer.sec_cik
    closed = [e for e in entries if (e.ticker, e.sec_cik) == key and _utc_timestamp(e.saved_at) <= now
              and _iso_date(e.end) < now.date()]
    if not closed:
        return None
    end = max(e.end for e in closed)
    if incomplete:
        return ExpectationReview(end, gap=f"Refresh filings before checking estimates for {end}.")
    quarter, reason = _direct_quarter(issuer, snapshot, inventory, now, end)
    if not quarter:
        return ExpectationReview(end, gap=f"Estimates for {end} · {reason}")
    if baseline and quarter.accepted_at <= baseline:
        return None
    latest = [e for e in closed if e.end == end]
    matched = [e for e in latest if quarter.matches(e)]
    lines = tuple(f"{_BASES[e.basis]} · Expected USD {Decimal(e.usd):,f} · {quarter.difference(e)}"
                  for e in matched)
    figures = tuple(MatchedEstimate(e, quarter.figures[e.basis]) for e in matched)
    gap = (f"Check dates and US GAAP definition for unmatched estimates ending {end} in Financials."
           if len(lines) < len(latest) else "")
    q = quarter.period
    label = f"{q.start} to {q.end} · 10-Q filed {q.filed} · Observed {q.observed_at[:10]}"
    return ExpectationReview(end, lines, label, q.source_url, gap, quarter.accepted_at if lines else None, figures)


def _entry_coverage(st, rows, ids, first):
    """Show only quarters entered by the owner that still accept estimates."""
    periods = {key: {} for key in ids}
    for entry in rows:
        key = entry.ticker, entry.sec_cik
        if key in periods and _iso_date(entry.end) >= first:
            periods[key].setdefault(entry.end, []).append(entry)
    if any(periods.values()):
        table = []
        for (ticker, _), by_end in periods.items():
            if not by_end:
                table.append((ticker, "No dates entered", "—", "—"))
            for end, entries in sorted(by_end.items()):
                starts = {e.start for e in entries}
                dates = f"{entries[0].start} to {end}" if len(starts) == 1 else f"Check dates ending {end}"
                labels = {e.basis in _INCOME: _BASES[e.basis] for e in entries}
                table.append((ticker, dates, labels.get(False, "Open"), labels.get(True, "Open")))
        st.caption("Your current and upcoming quarters · Named figures are locked. Open means you can still "
                   "add that estimate. Dates come only from your entries.")
        columns = ("Holding", "Entered fiscal dates", "Revenue", "Income")
        st.html(view._wrap(view._table("Estimate coverage", columns, table)))
    return periods


def _accuracy(st, closed):
    if not closed:
        return
    rows = []
    for (ticker, _cik, basis, timing), gaps in sorted(closed.items()):
        matched = [gap for gap in gaps.values() if gap is not None]
        latest = max((end for end, gap in gaps.items() if gap is not None), default="—")
        count = len(matched)
        signed = absolute = directions = "—"
        if count:
            mean = round(sum(matched) / count, 2)
            signed = f"{mean:+,.2f}" if mean else "0.00"
            absolute = f"{sum(map(abs, matched)) / count:,.2f}"
            directions = f"{sum(v < 0 for v in matched)} / {matched.count(0)} / {sum(v > 0 for v in matched)}"
        rows.append((ticker, _BASES[basis], timing, f"{count} of {len(gaps)}", latest, signed, absolute, directions))
    st.markdown("**Historical estimate accuracy**")
    st.caption("Grouped by company, US GAAP definition and whether you saved before or during the quarter. "
               "Each matched quarter counts once, including losses and zeroes. A positive average gap means "
               "reported amounts exceeded your estimates. Absolute error ignores direction.")
    columns = ("Holding", "Figure", "Timing", "Matched / closed", "Latest matched end", "Avg gap · USD",
               "Mean absolute error · USD", "Reported below / equal / above")
    st.html(view._wrap(view._table("Historical estimate accuracy", columns, rows)))


def _range_history(st, groups):
    if not groups:
        return
    rows = []
    for (ticker, _cik, basis, timing), closed in sorted(groups.items()):
        matched = [(entry, value) for entry, value in closed if value is not None]
        counts = width = outside = "—"
        if matched:
            distances = [entry.range_distance(value) for entry, value in matched]
            misses = [abs(d) for d in distances if d]
            counts = f"{sum(d < 0 for d in distances)} / {distances.count(0)} / {sum(d > 0 for d in distances)}"
            spans = [Decimal(e.high_usd) - Decimal(e.low_usd) for e, _ in matched]
            width = f"{sum(spans) / len(spans):,.2f}"
            if misses:
                outside = f"{sum(misses) / len(misses):,.2f}"
        rows.append((ticker, _BASES[basis], timing, f"{len(matched)} of {len(closed)}", counts, width, outside))
    st.markdown("**My forecast ranges**")
    st.caption("Only closed quarters with a locked range count. Width averages the high minus the low for matched "
               "quarters. Wider ranges can include more outcomes. The average miss measures distance to the nearest "
               "endpoint only when the result fell outside. A dash means no eligible observations.")
    columns = ("Holding", "Figure", "Timing", "Matched / closed", "Below / inside / above",
               "Avg width · USD", "Avg miss outside · USD")
    st.html(view._wrap(view._table("My forecast ranges", columns, rows)))


def _history(st, active, holdings, snapshots, inventories, today, version, focus, incomplete, project_root):
    groups = {(r.ticker, r.sec_cik, r.end): f"{r.ticker} · {r.end}" for r in reversed(active)}
    selection = "hp-expectation-history-" + version
    if focus:
        st.session_state[selection] = groups[focus]
    label = st.selectbox("Saved expectations", ["All held quarters", *groups.values()], key=selection)
    cutoff = min(_now(), datetime.combine(today, time.max, tzinfo=timezone.utc))
    quarters, closed, ranges, details = {}, {}, {}, []
    for row in reversed(active):
        key = row.ticker, row.sec_cik
        if label != "All held quarters" and groups[(*key, row.end)] != label:
            continue
        result, gap = _assessment(row, holdings[key], snapshots.get(key), inventories.get(key), cutoff,
                                  incomplete=key in incomplete, quarters=quarters)
        saved = _utc_timestamp(row.saved_at)
        timing = "Before" if saved.date() < _iso_date(row.start) else "During"
        if label == "All held quarters" and saved <= cutoff and _iso_date(row.end) < cutoff.date():
            group = (*key, row.basis, timing)
            closed.setdefault(group, {})[row.end] = gap
            if row.low_usd:
                reported = quarters[(*key, row.end)][0].figures[row.basis] if gap is not None else None
                ranges.setdefault(group, []).append((row, reported))
        details.append((row, timing, result))
    _accuracy(st, closed)
    _range_history(st, ranges)
    st.caption("Difference is reported minus expected USD. Percentages require a positive expectation.")
    cache = {}
    for row, timing, result in details:
        st.markdown(f"**{row.ticker} · {_BASES[row.basis]} · USD {Decimal(row.usd):,f}**"
                    f" · {row.start} to {row.end} · {timing} the quarter · Saved {row.saved_at[:19].replace('T', ' ')} UTC")
        if row.low_usd:
            st.caption(row.range_label)
        st.markdown(result, unsafe_allow_html=True)
        if _utc_timestamp(row.saved_at) <= cutoff and (row.has_context or label != "All held quarters"):
            render_estimate_context(st, row, project_root, cache)


def render_expectations(st, issuers, snapshots, *, today, inventories, profile_key, project_root, focus=None,
                        incomplete=()):
    if not issuers or not positions_enabled(profile_key):
        return
    holdings = {(i.ticker, i.sec_cik): i for i in issuers}
    if focus:
        if focus[:2] not in holdings:
            st.warning("The requested issuer is no longer held. Reopen Financials to check current holdings.")
            return
        st.session_state["hp-expectations"] = True
    with st.expander("My quarterly expectations", key="hp-expectations", on_change="rerun") as panel:
        if not panel.open:
            return
        try:
            rows, revision = expectations(project_root)
        except (OSError, ValueError, RecursionError):
            st.warning("Saved expectations could not be verified. They have been left unchanged.")
            return
        ids = tuple(holdings)
        version = sha256(_json([ids, revision])).hexdigest()[:20]
        active = [r for r in rows if (r.ticker, r.sec_cik) in holdings]
        if focus:
            if not any((r.ticker, r.sec_cik, r.end) == focus for r in active):
                st.warning("The requested quarter is no longer available. Reopen Financials to check saved estimates.")
                return
            st.session_state["hp-expectation-issuer"] = focus[:2]
        if st.session_state.pop("hp-expectation-saved", None) == ids:
            st.success("Expectation saved privately on this Mac.")
        if active:
            _history(st, active, holdings, snapshots, inventories, today, version, focus, incomplete, project_root)
        st.caption("Record your own US GAAP estimate before the quarter's final calendar date in UTC. "
                   "Estimates made before and during a quarter are identified separately. Analyst consensus is "
                   "unavailable. Results require a direct 10-Q with identical dates and accounting basis. "
                   "Check the issuer’s fiscal calendar first. Annual filings cannot supply a fourth quarter.")
        first = max(today, _now().date()) + timedelta(days=1)
        periods = _entry_coverage(st, rows, ids, first)
        key = st.selectbox("Holding", ids, format_func=lambda item: item[0], key="hp-expectation-issuer")
        cutoff = min(_now(), datetime.combine(today, time.max, tzinfo=timezone.utc))
        reference, _ = _direct_quarter(holdings[key], None if key in incomplete else snapshots.get(key),
                                       inventories.get(key), cutoff)
        if reference and reference.figures:
            period = reference.period
            labels = " · ".join(f"{_BASES[name]} ({name})" for name in reference.figures)
            source = _link(period.source_url, f"Filed {period.filed}")
            st.markdown(f"**Latest saved 10-Q definitions · {key[0]}** · {period.start} to {period.end} · {source}"
                        f"  \n{labels}", unsafe_allow_html=True)
        else:
            st.caption("No verified 10-Q definition for this holding. Check the original filing before saving.")
        open_dates = {f"{items[0].start} to {end}": items[0] for end, items in sorted(periods[key].items())
                      if len(items) == 1}
        selected = st.selectbox("Fiscal dates", ["Enter new dates", *open_dates]) if open_dates else None
        existing = open_dates.get(selected)
        bases = [b for b in _BASES if not existing or (b in _INCOME) != (existing.basis in _INCOME)]
        try:
            thesis_ref, thesis = _current_thesis(project_root, key, cutoff)
        except (OSError, ValueError, RecursionError):
            thesis_ref, thesis = "", None
            st.caption("Could not check the thesis in Notes. You can still save an estimate without a link.")
        period_key = existing.end if existing else "new"
        draft = f"hp-expectation-{version}-{key[0]}-{key[1]}-{period_key}"
        basis = st.selectbox("US GAAP figure", bases, format_func=_BASES.get, key=draft + "-basis")
        if existing:
            start, end = _iso_date(existing.start), _iso_date(existing.end)
        else:
            left, right = st.columns(2)
            start = left.date_input("Quarter starts", value=None, min_value=first - timedelta(days=105),
                                    key=draft + "-start")
            end = right.date_input("Quarter ends", value=None, min_value=first, key=draft + "-end")
        if (start and end and 70 <= (end - start).days <= 105 and end >= first and key not in incomplete):
            from src.holdings_estimate_outcomes import render_previous_lesson
            render_previous_lesson(st, holdings[key], active, snapshots.get(key), inventories.get(key),
                                   root=project_root, cutoff=cutoff, start=start, basis=basis)
        with st.form(f"{draft}-form-{basis}-{thesis_ref}"):
            amount = st.text_input("My expectation in full USD", max_chars=20,
                                   help="Enter dollars without commas or symbols. Use a minus sign for a loss.").strip()
            reason = st.text_input("What has to be true for this estimate? (optional)", max_chars=320).strip()
            alternative = st.text_input("What else could explain the result? (optional)", max_chars=320).strip()
            with st.expander("Add an expected range (optional)"):
                st.caption("Enter both endpoints in full USD. The matching 10-Q tests this range. "
                           "A result exactly on either endpoint counts as within range. "
                           "Saving a range requires version 3 support to reopen these estimates.")
                left, right = st.columns(2)
                low = left.text_input("Lowest expected USD", max_chars=20).strip()
                high = right.text_input("Highest expected USD", max_chars=20).strip()
            link = False
            if thesis:
                st.text(f"Current thesis · {thesis.recorded_at} · {thesis.summary}", width="stretch")
                link = st.checkbox("Link this thesis revision to my estimate")
            st.caption("Saving locks this entry on this Mac. One revenue and one income estimate per issuer and "
                       "quarter end. The Mac clock records the save time in UTC.")
            if st.form_submit_button("Save my expectation"):
                if not start or not end or not 70 <= (end - start).days <= 105 or end < first:
                    st.warning("Choose a direct quarter spanning 71–106 days inclusive and ending after today.")
                elif not _USD.fullmatch(amount):
                    st.warning("Use full dollars with up to 16 digits and two decimal places.")
                elif not _valid_range(low, amount, high):
                    st.warning("Enter a low and a higher amount that include your estimate, or leave both blank.")
                elif any(r.sec_cik == key[1] and r.end == end.isoformat()
                         and (r.basis in _INCOME) == (basis in _INCOME) for r in rows):
                    st.warning("An expectation for this measure and quarter end is already locked.")
                elif any(r.sec_cik == key[1] and r.end == end.isoformat() and r.start != start.isoformat()
                         for r in rows):
                    st.warning("A locked estimate has a different start. Select its exact quarter under Fiscal dates.")
                else:
                    try:
                        _save(project_root, ids, revision, key, start.isoformat(), end.isoformat(), basis, amount,
                              reason=reason, alternative=alternative, thesis_ref=thesis_ref if link else "",
                              low_usd=low, high_usd=high)
                        st.session_state["hp-expectation-saved"] = ids
                        st.rerun()
                    except (ValueError, OSError, RecursionError):
                        st.warning("Could not save. Check the holding, dates, thesis revision and saved estimates.")
