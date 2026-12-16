"""Dated, read-only briefs from verified Monitor rows and issuer-scoped notes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from math import isfinite

from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_company_prices import price_source_url
from src.personal_research_list import FilingUpdates


@dataclass(frozen=True)
class PriceReview:
    amount: str = "—"
    date_label: str = "No checked close"
    changes: tuple[str, ...] = ("—", "—", "—")
    source: str = ""
    periods: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewEvent:
    day: date
    ticker: str
    cik: str
    category: str
    detail: str
    source: str
    query: dict | None = None
    url: str = ""
    previous_query: dict | None = None


def _day(value):
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc).date() if stamp.tzinfo else None
    except (OverflowError, ValueError):
        return None


def _positive(value):
    return type(value) in (int, float) and 0 < value <= 1e20 and isfinite(value)


def price_review(issuer, status, today):
    """Compare raw completed closes only on the validated side of a split.

    These are observed bars, not a total-return series or evidence for valuation.
    A stale or unavailable result may explain an old close, never a new change.
    """
    if not status:
        return PriceReview()
    day, close = _day(status.get("close_date")), status.get("close")
    url = price_source_url(issuer.ticker.replace(".", "-"))
    state = status.get("price_status")
    if (not day or day > today or not _positive(close) or status.get("currency") != "USD"
            or status.get("price_url") != url or state not in {"checked", "stale", "unavailable", "not_attempted"}):
        return PriceReview(date_label="Check unavailable" if state == "unavailable" else "No verified close")
    age = (today - day).days
    label = f"{day} · {age}d ago" if age else str(day)
    amount = f"${close:,.2f}" if close >= 1 else f"${close:.5g}"
    if age > CURRENT_MAX_AGE_DAYS or state != "checked":
        return PriceReview(amount, f"{day} · Historical", source=url)
    base = PriceReview(amount, label, source=url)
    dates, values = [], []
    try:
        for stamp, value in status.get("closes") or ():
            observed = _day(stamp)
            if not observed or not _positive(value) or (dates and observed <= dates[-1]):
                return base
            dates.append(observed)
            values.append(value)
    except (ValueError, TypeError):
        return base
    if not dates or dates[-1] != day or values[-1] != close:
        return base
    changes, periods = [], []
    for steps, max_days in ((1, 5), (5, 11), (21, 40)):
        if len(values) <= steps or (day - dates[-steps-1]).days > max_days:
            changes.append("—")
            continue
        pct = (close / values[-steps-1] - 1) * 100
        if not isfinite(pct):
            changes.append("—")
            continue
        changes.append(f"{pct:+.2f}%")
        periods.append(f"{steps} bars from {dates[-steps-1]} at USD {values[-steps-1]:,.6g}")
    return PriceReview(amount, label, tuple(changes), url, tuple(periods))


def note_query(issuer):
    return dict(mode="research", page="company-workbench", ticker=issuer.ticker, section="notes",
                notes_cik=issuer.sec_cik)


def review_events(rows, updates, *, today, days):
    """Return events in an inclusive UTC window and upcoming items separately.

    Use filing dates for releases, never refresh timestamps. A second observation
    of an accession does not make it a second event. Do not infer a due date.
    """
    if days not in (1, 7, 30):
        raise ValueError("Select a daily, weekly or monthly brief")
    first = today - timedelta(days=days - 1)
    recent, upcoming = [], []
    for issuer, evidence, follow in rows:
        ticker, cik = issuer.ticker, issuer.sec_cik
        if evidence.issuer != issuer:
            continue
        checked = updates.get((ticker, cik), FilingUpdates())
        seen = set()
        for filing in (evidence.current, checked.periodic, *checked.current_reports):
            if filing is None:
                continue
            day = _day(filing.filed)
            key = getattr(filing, "accession", "") or filing.source_url
            observed = _day(filing.observed_at)
            if not day or not observed or observed > today or not first <= day <= today or key in seen:
                continue
            seen.add(key)
            tag = " · Results of operations" if getattr(filing, "results_item", False) else ""
            recent.append(ReviewEvent(day, ticker, cik, "Filing", filing.form + tag, "SEC",
                          evidence.workbench_query if filing is evidence.current else None,
                          getattr(filing, "filing_url", "") or filing.source_url))
        notes = note_query(issuer)
        if follow.note_status != "available":
            continue
        due = _day(follow.journal_due)
        if due and due >= today:
            upcoming.append(ReviewEvent(due, ticker, cik, "Review", "Review thesis", "Journal", notes))
        if follow.journal:
            for entry in follow.journal.entries:
                day = _day(entry.recorded_at)
                if day and first <= day <= today:
                    recent.append(ReviewEvent(day, ticker, cik, "Journal", entry.summary,
                                  entry.source_ref or entry.entry_type.replace("_", " "), notes))
        for event in follow.catalysts:
            day = _day(event.effective_at)
            if (event.evidence_state != "supported" or not day or day < first
                    or not all(_day(stamp) and _day(stamp) <= today
                               for stamp in (event.retrieved_at, event.published_at))):
                continue
            target = upcoming if day >= today else recent
            target.append(ReviewEvent(day, ticker, cik, event.event_type.replace("_", " ").capitalize(),
                                      event.title, event.source_ref, notes))
        for outcome in follow.outcomes:
            day = _day(outcome.reviewed_at)
            if day and first <= day <= today:
                recent.append(ReviewEvent(day, ticker, cik, "Outcome", outcome.outcome_state.replace("_", " ")
                                          + " · " + outcome.summary, outcome.source_ref, notes))
    recent.sort(key=lambda event: (-event.day.toordinal(), event.ticker, event.category))
    upcoming.sort(key=lambda event: (event.day, event.ticker))
    return tuple(recent), tuple(upcoming)


_MODEL_FIELDS = (
    ("revenue_growth", "Revenue growth"), ("fcf_margin", "FCFF margin"), ("wacc", "WACC"),
    ("terminal_growth", "Terminal growth"), ("forecast_years", "Years"),
)


def assumption_changes(before, after):
    from src.online_research_tools import saved_scenario_inputs

    previous, current = saved_scenario_inputs(before), saved_scenario_inputs(after)
    if not previous or not current or any(before[k] != after[k] for k in ("profile_key", "ticker", "sec_cik")):
        return ""
    if before["scenario"]["currency"] != after["scenario"]["currency"]:
        return ""
    changes = []
    for field, label in _MODEL_FIELDS:
        if previous[field] == current[field]:
            continue
        if field == "forecast_years":
            left, right = str(previous[field]), str(current[field])
        else:
            left, right = (f"{inputs[field]*100:.6g}%" for inputs in (previous, current))
        if left != right:
            changes.append(f"{label} {left} → {right}")
    return " · ".join(changes)


def saved_changes(issuer, profile, *, project_root, today, days):
    """Describe saves in this window. A save date does not date the underlying filing."""
    from src.online_research_context_store import (
        MAX_SNAPSHOTS_PER_SCOPE, compare_research_contexts, list_research_contexts,
    )
    from src.personal_research_list import personal_research_list_enabled
    if days not in (1, 7, 30) or not personal_research_list_enabled(profile):
        raise ValueError("Private dated research only")
    first = today - timedelta(days=days - 1)
    saved = list_research_contexts(profile_key=profile, ticker=issuer.ticker, sec_cik=issuer.sec_cik,
                                  limit=MAX_SNAPSHOTS_PER_SCOPE, project_root=project_root)
    events = []
    for index, snapshot in enumerate(saved):
        day = _day(snapshot["saved_at"])
        if not day or day < first or day > today:
            continue
        prior = saved[index + 1] if index + 1 < len(saved) else None
        diff = compare_research_contexts(prior, snapshot)
        topics = []
        assumption_detail = ""
        if prior is None:
            topics.append("First saved observation")
        else:
            if diff["financial_changed"]:
                topics.append("Financial evidence")
            if diff["filing_changed"]:
                topics.append("Filing coverage")
            if "peer_read_through" in diff["changed_sections"]:
                topics.append("Peer valuation context")
            if diff["assumptions_changed"]:
                assumption_detail = assumption_changes(prior["context"], snapshot["context"])
                topics.append("Hypothetical inputs · " + assumption_detail if assumption_detail else "Scenario assumptions")
            if diff["notes_changed"]:
                topics.append("Research notes")
            if not topics and diff["status"] == "changed":
                topics.append("Source version or evidence availability")
        if not topics:
            continue
        query = dict(mode="research", page="company-workbench", ticker=issuer.ticker,
                     section="valuation" if assumption_detail else "overview",
                     research_cik=issuer.sec_cik, research_snapshot=snapshot["snapshot_id"])
        events.append(ReviewEvent(day, issuer.ticker, issuer.sec_cik, "Saved research", " · ".join(topics),
                                  f"Observed {snapshot['observed_at']} · {snapshot['snapshot_id'][:12]}", query,
                                  previous_query=dict(query, research_snapshot=prior["snapshot_id"])
                                  if assumption_detail else None))
    return tuple(events)
