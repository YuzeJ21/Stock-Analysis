"""Reconstruct two owner research views from retained, time-stamped local records."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from src import holdings_review as view
from src.company_operating_metrics import _metrics
from src.company_research_notes import CompanyNotesScope, load_company_notes
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_store import operating_evidence
from src.holdings_dated_challenge import render_challenge
from src.holdings_earnings_hurdle import _original
from src.holdings_expectations import _BASES, _direct_quarter, expectations
from src.holdings_fundamentals import quarter_sources
from src.holdings_guidance import saved_guidance
from src.holdings_hurdle_store import saved_hurdles
from src.holdings_hypothesis_store import load_hypotheses
from src.holdings_intelligence import _recorded
from src.holdings_portfolio_valuation import _multiple
from src.holdings_scenarios import scenario_dollars, scenario_rate
from src.holdings_valuation_memory import _label
from src.personal_research_list import latest_saved_filing_inventory
from src.research_thesis_journal import derive_journal_state
from src.verified_workbench_evidence import _private_evidence_available

_ET = ZoneInfo("America/New_York")
_ERRORS = (ValueError, TypeError, OSError, OverflowError, KeyError, AttributeError, RecursionError)


def cutoff(day, now):
    """Use the selected Eastern calendar day even over changes in UTC offset."""
    return min(now, datetime.combine(day, time.max, _ET).astimezone(timezone.utc))


@dataclass(frozen=True)
class Archive:
    notes: tuple = ()
    targets: tuple = ()
    readings: tuple = ()
    guidance: tuple = ()
    forecasts: tuple = ()
    plans: tuple | None = None
    groups: tuple = ()
    saves: tuple = ()
    unavailable: tuple = ()


def load_archive(root, key, profile, history, *, include_prices=False):
    missing = []

    def read(label, loader, fallback=()):
        try:
            return loader()
        except _ERRORS:
            missing.append(label)
            return fallback

    notes = read("thesis", lambda: load_company_notes(CompanyNotesScope("local", *key), project_root=root).journal)
    targets, readings = read("operating history", lambda: operating_evidence(
        root, profile_revision=profile.revision), ((), ()))
    guidance = read("guidance", lambda: saved_guidance(root)[0])
    forecasts = read("expectations", lambda: expectations(root)[0])
    plans = read("valuation", lambda: saved_hurdles(root)[0]) if include_prices else None
    groups = read("shared assumptions", lambda: load_hypotheses(root)[0])
    held = {p.identity for p in profile.positions}
    groups = tuple(g for g in groups if key in g.group[2] and held.issuperset(g.group[2]))
    return Archive(notes, targets, readings, guidance, forecasts, plans, groups, tuple(history.get(key, ())),
                   tuple(missing))


@dataclass(frozen=True)
class Item:
    label: str
    value: str
    stamp: datetime
    kind: str
    source: str = ""
    url: str = ""
    basis: tuple = ()
    period: str = ""


@dataclass(frozen=True)
class Review:
    key: tuple
    at: datetime
    items: dict
    notes: tuple
    snapshots: tuple
    inventory: dict | None
    quarter: object
    gaps: tuple


def _journal(notes, key, at):
    known = tuple(e for e in notes if e.profile_key == "local" and e.ticker == key[0] and _recorded(e) <= at)
    state = derive_journal_state(known, profile_key="local", ticker=key[0], as_of=at.isoformat())
    if not state.current_thesis:
        return ()
    ordered = sorted(known, key=_recorded)
    start = ordered.index(state.current_thesis)
    return tuple(e for e in ordered[start:] if e.thesis_id == state.current_thesis.thesis_id)


def _notes(items, rows):
    for row in rows:
        label = "Thesis" if row.entry_type == "thesis" else _label(row)
        if row.entry_type == "evidence" and row.evidence_direction == "supporting":
            label = "Supporting evidence"
        if label:
            source = " · ".join(x for x in (row.source, row.source_ref, row.source_published_at) if x)
            items["journal", label] = Item(label, row.summary, _recorded(row), "Owner record", source,
                                           basis=(row.entry_id,))


def _known(rows, key, at):
    return sorted((r for r in rows if (r.ticker, r.sec_cik) == key and _utc_timestamp(r.saved_at) <= at),
                  key=lambda r: _utc_timestamp(r.saved_at))


def _operating(items, key, archive, at):
    for kind, rows in (("Operating result", archive.readings), ("Management target", archive.targets),
                       ("Revenue guidance", archive.guidance), ("My estimate", archive.forecasts)):
        for r in _known(rows, key, at):
            metric = r.metric if hasattr(r, "metric") else _BASES[r.basis]
            label = f"{kind} · {metric} · {r.end}"
            if kind == "My estimate":
                value = view.exact_usd(Decimal(r.usd))
                if r.low_usd:
                    value += f" · {r.low_usd} to {r.high_usd} USD"
                item = Item(label, value, _utc_timestamp(r.saved_at), kind, r.reason, basis=(r.start, r.basis))
            else:
                value = r.amount if kind == "Operating result" else r.interval
                if hasattr(r, "unit") and value != "Withdrawn":
                    value += f" {r.unit}"
                definition = f"{r.definition} · {r.timing} · " if hasattr(r, "definition") else ""
                text = r.excerpt if hasattr(r, "excerpt") else r.wording
                basis = r.series if hasattr(r, "series") else (r.basis,)
                item = Item(label, value, _utc_timestamp(r.saved_at), kind,
                            f"Published {r.published} · {definition}{text}", r.source, (r.start, *basis))
            items[kind, metric, r.end] = item


def _retained(saves, key, at):
    # Exclude late saves even when the filing itself predates the selected day.
    eligible = []
    for s in saves:
        if (s.get("ticker"), s.get("sec_cik"), s.get("profile_key")) != (*key, "local"):
            continue
        observed, saved = _utc_timestamp(s.get("observed_at")), _utc_timestamp(s.get("saved_at"))
        if not observed or not saved or observed > saved:
            raise ValueError("Invalid snapshot chronology")
        if saved <= at:
            eligible.append(s)
    return tuple(sorted(eligible, key=lambda s: _utc_timestamp(s["saved_at"]), reverse=True))


def _filing(items, key, issuer, saves, at, gaps):
    if not saves:
        gaps.append("No retained filing capture by this date.")
        return None, None
    inventory = latest_saved_filing_inventory(saves, issuer, as_of=at)
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    if not inventory:
        gaps.append("No verified inventory at this date.")
        return None, None
    report, issue = _direct_quarter(issuer, source, inventory, at)
    if not report:
        gaps.append("Direct quarter unavailable. " + issue)
        return inventory, None
    if report.conflicts:
        gaps.append("Conflicting copies of the quarter. Affected figures withheld.")
    period = report.period
    metrics = _metrics((period,))
    for field in ("revenue", "operating_income_ratio", "cash_generation_ratio"):
        m = metrics.get(field)
        if not m:
            continue
        value = view.pct(m.value, signed=False) if m.percent else view.exact_usd(Decimal(str(m.value)))
        items["filing", field] = Item(m.label, f"{value} · {period.end}", _utc_timestamp(saves[0]["saved_at"]),
                                      "Filed result", f"10-Q · {period.start} to {period.end} · SEC accepted "
                                      f"{report.accepted_at.isoformat()}", period.source_url, m.definitions, period.end)
    return inventory, report


def _valuation(items, issuer, plan, saves, at, gaps):
    saved = _utc_timestamp(plan.saved_at)
    terms = (f"{plan.years} periods · {plan.rate:+g}% annual price change · "
             f"{_multiple(plan.low)} and {_multiple(plan.high)} exits")
    items["valuation", "terms"] = Item("My valuation assumptions", terms, saved, "Assumption", basis=plan.inputs)
    if plan.operating:
        sales, margin, shares = plan.operating
        value = f"{sales:,}M USD sales · {margin:g}% earnings margin · {shares:,}M diluted shares"
        items["valuation", "business"] = Item("My exit business case", value, saved, "Assumption", basis=plan.operating)
    original = _original(plan, issuer, saves, at)
    if not original:
        gaps.append("The last valuation's exact capture cannot be verified. Price and EPS targets withheld.")
        return
    _, _, subject, end, cases = original
    value = f"{scenario_dollars(subject['price'])} · {subject['price_date']}"
    source = f"Annual EPS {scenario_dollars(subject['eps'])} · {subject['period_end']} · Original valuation capture"
    items["valuation", "price"] = Item("Close used in my plan", value, saved, "Plan input", source,
                                         subject["filing_ref"], (subject["price_date"], subject["price"]))
    values = " · ".join(f"{_multiple(pe)} requires {scenario_dollars(eps)} EPS ({scenario_rate(growth)} per year)"
                        for pe, eps, growth in cases)
    items["valuation", "eps"] = Item("What the price required", f"{end} · {values}", saved, "Calculation", source,
                                       subject["filing_ref"], (end, tuple(cases)))


def reconstruct(issuer, archive, at):
    key = issuer.ticker, issuer.sec_cik
    items, gaps = {}, []
    notes, saves, inventory, report = (), (), None, None
    try:
        notes = _journal(archive.notes, key, at)
        _notes(items, notes)
    except _ERRORS:
        gaps.append("Thesis chronology unavailable.")
    if not notes:
        gaps.append("No verified thesis at this date.")
    try:
        saves = _retained(archive.saves, key, at)
        inventory, report = _filing(items, key, issuer, saves, at, gaps)
    except _ERRORS:
        gaps.append("Filing chronology unavailable.")
    _operating(items, key, archive, at)
    plans = _known(archive.plans or (), key, at)
    if plans:
        try:
            _valuation(items, issuer, plans[-1], saves, at, gaps)
        except _ERRORS:
            gaps.append("The saved valuation cannot be replayed.")
    elif archive.plans is not None:
        gaps.append("No verified valuation plan by this date.")
    for group in archive.groups:
        if key not in group.group[2] or _utc_timestamp(group.saved_at) > at:
            continue
        links = " · ".join(f"{link.ticker} — {link.role}" for link in group.links)
        tests = " · ".join(f"{link.ticker} — {link.test}" for link in group.links)
        items["group", group.group] = Item(group.event, links, _utc_timestamp(group.saved_at), "Shared assumption",
                                            f"{group.question} · Tests · {tests}")
    return Review(key, at, items, notes, saves, inventory, report, tuple(gaps))


def change(before, after):
    if not before:
        return "First recorded" if after.kind != "Filed result" else "First retained filing"
    if not after:
        return "Outside this thesis" if before.kind == "Owner record" else "Unavailable at later date"
    if after.kind == "Filed result" and before.period != after.period:
        return "New quarter" if after.period > before.period else "Earlier period only"
    if before.kind in ("Operating result", "Filed result", "Management target", "Revenue guidance"):
        if before.basis != after.basis:
            return "Different basis"
        if after.value == "Withdrawn" and before.value != after.value:
            return "Withdrawn"
        if before.kind == "Operating result" and before != after:
            return "Corrected reading"
        if before.kind == "Filed result" and (before.value, before.source, before.url) != (
                after.value, after.source, after.url):
            return "Same quarter changed"
    if (before.value, before.basis, before.source, before.url) == (after.value, after.basis, after.source, after.url):
        return "Unchanged"
    return {"Assumption": "Revised assumption", "Calculation": "Recalculated", "Plan input": "New plan input",
            "Owner record": "New owner record", "Shared assumption": "Revised link"}.get(after.kind, "Revised target")


def _sources(st, point, label, scope):
    st.markdown(f"**{label} · {point.at.astimezone(_ET):%Y-%m-%d %H:%M} ET**")
    seen = set()
    for i, item in enumerate(point.items.values()):
        ref = item.stamp, item.source, item.url
        if ref in seen:
            continue
        seen.add(ref)
        st.text(f"{item.kind} · {item.label} · Saved {item.stamp.astimezone(_ET):%Y-%m-%d %H:%M} ET"
                + (f"\n{item.source}" if item.source else ""), width="stretch")
        if item.url:
            st.link_button(f"Source for {item.label}", item.url, key=_scope(scope, label, i))


def render_dated_review(st, issuer, profile, root, now, history):
    key = issuer.ticker, issuer.sec_cik
    if (not _private_evidence_available() or profile.unmatched or not profile.confirmed
            or key not in {p.identity for p in profile.positions}):
        return
    scope = _scope("two-dates", key, profile.revision)
    st.markdown(f"**{issuer.ticker} · What changed between reviews?**")
    today = now.astimezone(_ET).date()
    left, right = st.columns(2)
    earlier = left.date_input("Earlier review (ET)", value=today-timedelta(days=90), max_value=today, key=scope+"-a")
    later = right.date_input("Later review (ET)", value=today, max_value=today, key=scope+"-b")
    if not earlier or not later or earlier >= later:
        st.caption("Choose an earlier day followed by a later day.")
        return
    st.caption("Each date uses what was saved by the end of that Eastern day, or now for today. Publication can "
               "precede recording. Prices belong to saved plans. Shared roles are your assumptions about current "
               "companies. Historical position weights are unknown.")
    include_prices = st.checkbox("Include saved valuation plans", key=scope+"-plans")
    archive = load_archive(root, key, profile, history, include_prices=include_prices)
    if archive.unavailable:
        st.warning("Could not verify private history for " + ", ".join(archive.unavailable) + ".")
    before, after = (reconstruct(issuer, archive, cutoff(day, now)) for day in (earlier, later))
    rows, same = [], []
    for k in dict.fromkeys((*before.items, *after.items)):
        a, b = before.items.get(k), after.items.get(k)
        state = change(a, b)
        row = ((b or a).label, a.value if a else "—", b.value if b else "—", state)
        (same if state == "Unchanged" else rows).append(row)
    if rows or same:
        fields = ("Record", str(earlier), str(later), "What changed")
        st.caption(f"{len(rows)} changed or newly visible · {len(same)} unchanged. A dash means unavailable.")
        st.html(view._wrap(view._table("Investment review by date", fields, rows+same)))
        with st.expander("Inspect dates, definitions and sources"):
            _sources(st, before, "Earlier", scope)
            _sources(st, after, "Later", scope)
    for day, point in ((earlier, before), (later, after)):
        if point.gaps:
            st.caption(f"{day} · " + " ".join(point.gaps))
    render_challenge(st, issuer, archive, before, after, scope)
