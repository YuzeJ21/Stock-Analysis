"""Earlier operating readings paired with later forecast errors without hindsight corrections."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256

from src import holdings_business_store as store, holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _as_of, _baseline, _difference, _scope
from src.holdings_fundamentals import quarter_sources
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_measure_guidance import similar_quarter_length
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision


@dataclass(frozen=True)
class Movement:
    earlier: store.BusinessReading
    last: store.BusinessReading
    lag: str
    corrections: tuple

    @property
    def direction(self):
        delta = Decimal(self.last.amount) - Decimal(self.earlier.amount)
        return "Up" if delta > 0 else "Down" if delta < 0 else "Flat"

    @property
    def group(self):
        return self.last.series, self.lag, self.direction


def movements(records, key, start, end, lock, now):
    """Only immediately preceding quarters, or observations one reporting interval behind."""
    through = (start - timedelta(days=1)).isoformat()
    available = _as_of(records, key, through, lock, strict=True)
    updated = _as_of(records, key, through, now)
    tied = {r.metric for r in records if r.identity == key and r.end < start.isoformat()
            and _utc_timestamp(r.saved_at) == lock}
    for metric, series in sorted(available.items()):
        if metric in tied:
            continue
        last = max(series.values(), key=lambda r: r.end)
        gap = (start - _iso_date(last.end)).days - 1
        if (gap != 0 and not 71 <= gap <= 106) or not similar_quarter_length(last, start, end):
            continue
        earlier, issue = _baseline(last, series.values(), False)
        if issue:
            continue
        corrections = tuple(updated[metric][row.end] for row in (earlier, last)
                            if updated[metric][row.end] != row)
        yield Movement(earlier, last, "Adjacent" if not gap else "71–106 days", corrections)


@dataclass(frozen=True)
class Observation:
    movement: Movement
    entry: forecasts.Expectation
    actual: Decimal
    source: str
    accepted: str

    @property
    def error(self):
        return self.actual - Decimal(self.entry.usd)

    @property
    def status(self):
        return "Too low" if self.error > 0 else "Too high" if self.error < 0 else "Exact"


def _observations(entry, report, inventory, readings, now):
    key = entry.ticker, entry.sec_cik
    lock = _utc_timestamp(entry.saved_at)
    anchor = original_period_filing(inventory, entry.end) if inventory else None
    if (not report or not report.matches(entry) or not anchor or anchor["form"] != "10-Q"
            or anchor["accession"] != report.period.accession or anchor["source_url"] != report.period.source_url
            or _utc_timestamp(anchor["accepted_at"]) != report.accepted_at or not lock < report.accepted_at <= now):
        return
    for move in movements(readings, key, _iso_date(entry.start), _iso_date(entry.end), lock, now):
        yield Observation(move, entry, report.figures[entry.basis], report.period.source_url, anchor["accepted_at"])


def _source(st, move, token):
    st.text(f"{move.last.metric} · {move.last.definition} · {move.last.unit} · {move.last.timing}", width="stretch")
    for i, item in enumerate((move.earlier, move.last, *move.corrections)):
        label = "Later correction" if i > 1 else "As recorded"
        st.text(f"{label} · {item.start} to {item.end} · {item.amount} {item.unit} · {item.definition}\n"
                f"Published {item.published} · Entered {item.saved_at}\n{item.excerpt}", width="stretch")
        st.link_button(f"{label} · Source for {item.end}", item.source, key=_scope(token, i, item))


def _show(st, cases, *, drafting):
    rows = []
    for case in cases:
        e, m = case.entry, case.movement
        rows.append((e.ticker, forecasts._BASES[e.basis], e.end, m.last.metric, m.last.end, m.lag,
                     _difference(m.last, m.earlier), case.status, view.exact_usd(case.error, signed=True),
                     "Yes" if m.corrections else "No"))
    fields = ("Holding", "Estimate", "Quarter end", "Earlier measure", "Through", "Gap to start",
              "Change", "Estimate was", "Filed minus lock", "Corrected later")
    title = "Comparable moves before earlier forecasts" if drafting else "Operating measures before forecast lock"
    st.html(view._wrap(view._table(title, fields, rows)))
    st.caption("Each row uses two adjacent owner readings recorded strictly before the forecast. The gap runs "
               "from the last measure to the forecast period. One forecast can appear for several measures. "
               "Later corrections never replace the original comparison. These associations cannot establish cause.")


def history(st, root, profile, details, inventories, current, now):
    pairs = [(e, q) for e, _, _, q in details if q and current((e.ticker, e.sec_cik))]
    if not pairs:
        return
    try:
        _, readings = store.operating_evidence(root, profile_revision=profile.revision)
    except (ValueError, OSError, RecursionError):
        return
    if not readings:
        return
    cases = [case for e, q in pairs for case in _observations(
        e, q, inventories.get((e.ticker, e.sec_cik)), readings, now)]
    if not cases:
        return
    with st.expander("What did I know about the business before my forecasts?"):
        _show(st, cases, drafting=False)
        token = _scope("prior-movements", cases)
        labels = [f"{c.entry.ticker} · {forecasts._BASES[c.entry.basis]} · {c.entry.end} · {c.movement.last.metric}"
                  for c in cases]
        selected = st.selectbox("Check the readings behind a forecast", labels, key=token)
        case = cases[labels.index(selected)]
        _source(st, case.movement, token)
        st.text(f"Locked {case.entry.saved_at} · {view.exact_usd(Decimal(case.entry.usd))}\n"
                f"Accepted {case.accepted} · {view.exact_usd(case.actual)}", width="stretch")
        st.link_button(f"Outcome · 10-Q · {case.entry.end}", case.source, key=token+"-filed")


def replay(entries, draft, context, readings):
    key = draft.ticker, draft.sec_cik
    now = context["now"]
    start, end = _iso_date(draft.start), _iso_date(draft.end)
    active = {m.group: m for m in movements(readings, key, start, end, now, now)}
    if not active or key in context["incomplete"]:
        return ()
    inventory = forecasts._current_inventory(key, context["inventories"].get(key), now, coverage=context["coverage"],
                                             checks=context["checks"])
    if not inventory:
        return ()
    recent = forecasts._comparable_estimates(entries, key, start, draft.basis, now)[:4]
    cases = []
    for e in recent:
        if not similar_quarter_length(e, start, end):
            continue
        q, _ = forecasts._direct_quarter(context["issuers"][key], context["snapshots"].get(key), inventory, now, e.end)
        for case in _observations(e, q, inventory, readings, now):
            if case.movement.group in active:
                cases.append((active[case.movement.group], case))
    return tuple(cases)


def _ticket(rows, profile, monitor):
    return sha256(repr(rows).encode()).hexdigest(), profile.revision, monitor


def preview(st, root, profile, entries, draft, context):
    try:
        _, readings = store.operating_evidence(root, profile_revision=profile.revision)
        cases = replay(entries, draft, context, readings)
    except (ValueError, OSError, RecursionError):
        st.caption("Earlier operating readings could not be verified.")
        return ()
    if not cases:
        return ()
    with st.expander("When the same measure moved this way before"):
        st.caption("Up to four earlier forecasts with the same issuer, accounting figure and timing. "
                   "Only the same measure, definition, units, gap category and direction qualify.")
        for move in dict.fromkeys(m for m, _ in cases):
            group = [case for m, case in cases if m == move]
            name = move.last.metric
            change = _difference(move.last, move.earlier)
            low = sum(c.error > 0 for c in group)
            high = sum(c.error < 0 for c in group)
            st.text(f"{name} · {move.direction} · {change} through {move.last.end}\n"
                    f"Earlier estimates · {low} too low · {high} too high · {len(group)-low-high} exact",
                    width="stretch")
            if len(group) >= 2 and len(group) in (low, high):
                st.text("Those estimates missed in the same direction. What evidence would make the relationship "
                        "different this time?")
            _source(st, move, _scope("current", move))
        _show(st, [c for _, c in cases], drafting=True)
    return _ticket(cases, profile, _monitor_revision(st))


def still_matches(root, fd, profile, entries, draft, context, now, receipt):
    if (not context or profile.revision != receipt[1] or monitor_cache_revision(fd, "local") != receipt[2]):
        return False
    key = draft.ticker, draft.sec_cik
    _, readings = store.operating_evidence(root, directory=fd, profile_revision=profile.revision)
    saves = list_research_contexts(profile_key="local", ticker=key[0], sec_cik=key[1],
                                   project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
    if not saves:
        return False
    fresh = dict(context, now=now, snapshots=quarter_sources({key: saves[0]}, {key: saves}))
    return _ticket(replay(entries, draft, fresh, readings), profile, receipt[2]) == receipt
