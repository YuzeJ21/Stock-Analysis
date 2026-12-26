"""Dated, read-only briefs from verified Monitor rows and issuer-scoped notes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_scenarios import _hold
from src.holdings_sessions import observed_close, trailing_sessions
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_company_prices import price_source_url
from src.personal_research_list import FilingUpdates, question_stamp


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


def verified_quote_url(issuer, status):
    url = price_source_url(issuer.ticker.replace(".", "-"))
    if (status.get("price_source", "Yahoo") == "Yahoo" and status.get("price_url") == url
            and status.get("currency") == "USD" and _positive(status.get("close"))):
        return url
    return ""


def valid_close_time(day, status, today, *, now=None, historical=False):
    # Date-only calculations use the requested day. A recorded timestamp must
    # be no later than the review, even if the claimed close date is older.
    cutoff = now or datetime.combine(today, time.max, timezone.utc)
    if "price_success_at" in status:
        observed = _utc_timestamp(status["price_success_at"])
        if now is None:
            current = datetime.now(timezone.utc)
            cutoff = current if historical else min(current, cutoff)
    else:
        observed = cutoff
    return observed_close(day, observed, cutoff)


def price_review(issuer, status, today):
    """Compare raw completed closes only on the validated side of a split.

    These are observed bars, not a total-return series or evidence for valuation.
    A stale or unavailable result may explain an old close, never a new change.
    """
    if not status:
        return PriceReview()
    day, close = _day(status.get("close_date")), status.get("close")
    url = verified_quote_url(issuer, status)
    state = status.get("price_status")
    if (not day or day > today or not url or not valid_close_time(day, status, today)
            or state not in {"checked", "stale", "unavailable", "not_attempted"}):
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
    split = _day(status.get("last_split"))
    if status.get("split_review_date") or (status.get("last_split") is not None and (not split or split > day)):
        return base
    for steps in (1, 5, 21):
        if (len(values) <= steps or (split and dates[-steps-1] < split)
                or tuple(map(str, dates[-steps-1:])) != trailing_sessions(day, steps + 1)):
            changes.append("—")
            continue
        pct = (close / values[-steps-1] - 1) * 100
        if not isfinite(pct):
            changes.append("—")
            continue
        changes.append(f"{pct:+.2f}%")
        period = "1 session" if steps == 1 else f"{steps} sessions"
        periods.append(f"{period} from {dates[-steps-1]} at USD {values[-steps-1]:,.6g}")
    return PriceReview(amount, label, tuple(changes), url, tuple(periods))


def has_filing_baseline(issuer, evidence):
    """A standalone annual review does not establish a submissions cutoff."""
    inventory = evidence.saved_inventory.inventory
    return (inventory is not None and not evidence.saved_inventory.unavailable
            and (inventory.get("ticker"), inventory.get("sec_cik")) == (issuer.ticker, issuer.sec_cik))


def filing_baseline_time(issuer, evidence):
    if issuer != evidence.issuer or not has_filing_baseline(issuer, evidence):
        return None
    return _utc_timestamp(evidence.saved_inventory.inventory.get("observed_at"))


def check_predates_baseline(issuer, evidence, observed_at):
    baseline = filing_baseline_time(issuer, evidence)
    stamp = _utc_timestamp(observed_at)
    return bool(baseline and stamp and stamp < baseline)


def filing_matches(update, stamp):
    """Return whether any reports match the check, and whether any belong to another observation."""
    if not update:
        return False, False
    reports = (*update.periodic, *update.current_reports)
    matched = sum(_utc_timestamp(item.observed_at) == stamp for item in reports)
    return matched > 0, matched != len(reports)


def research_values(result):
    """Keep every held identity even when the common valuation cannot support review weights."""
    eligible = not _hold(result) and all(row["weight_pct"] is not None for row in result["positions"])
    values = stock_values(result["positions"]) if eligible else {}
    return {(r["ticker"], r["sec_cik"]): values.get(r["ticker"]) for r in result["positions"]}


def holding_follow_ups(result, rows, updates, checks, *, now):
    """Show what part of the displayed stocks has a follow-up, independently of research gaps."""
    if result["historical"]:
        return None
    names = research_values(result)
    tracked = {(i.ticker, i.sec_cik): (i, evidence, follow) for i, evidence, follow in rows}
    tasks = {"Filings since baseline": [], "Thesis review due": [], "Open filing questions": []}
    gaps = {"Missing filing baseline": [], "SEC check needed": [], "Filing comparison incomplete": [],
            "Check predates saved evidence": [], "Incomplete private records": []}
    for key in names:
        if key not in tracked:
            gaps["Incomplete private records"].append(key)
            continue
        issuer, evidence, follow = tracked[key]
        check = checks.get(key) or {}
        stamp = _utc_timestamp(check.get("filing_success_at"))
        checked = check.get("filing_status") == "checked" and stamp is not None and stamp <= now
        if not checked or now - stamp > timedelta(hours=24):
            gaps["SEC check needed"].append(key)
        baseline = filing_baseline_time(issuer, evidence)
        if baseline is None or baseline > now:
            gaps["Missing filing baseline"].append(key)
        elif checked and stamp < baseline:
            gaps["Check predates saved evidence"].append(key)
        elif checked:
            matching, mismatch = filing_matches(updates.get(key), stamp)
            if matching:
                tasks["Filings since baseline"].append(key)
            if mismatch or check.get("filing_comparison_incomplete"):
                gaps["Filing comparison incomplete"].append(key)
        if follow.journal_due and follow.journal_due <= now.date().isoformat():
            tasks["Thesis review due"].append(key)
        questions = sum(question_stamp(issuer, question, cutoff=now) is not None for question in follow.open_questions)
        if questions:
            tasks["Open filing questions"].append(key)
        if (questions != len(follow.open_questions) or follow.note_status == "unavailable"
                or follow.question_scope_status in {"unavailable", "incomplete"}):
            gaps["Incomplete private records"].append(key)

    def group(keys):
        unique = tuple(dict.fromkeys(keys))
        weight = None
        if names and None not in names.values():
            _, weight = stock_exposure(names, unique)
        return tuple(ticker for ticker, _ in unique), weight

    return dict(total=len(names), flagged=group(key for keys in tasks.values() for key in keys),
                gaps=group(key for keys in gaps.values() for key in keys),
                incomplete_checks=frozenset(gaps["Filing comparison incomplete"]),
                categories={label: group(keys) for label, keys in (tasks | gaps).items() if keys})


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
        for filing in (evidence.current, *checked.periodic, *checked.current_reports):
            if filing is None:
                continue
            day = _day(filing.filed)
            key = getattr(filing, "accession", "") or filing.source_url
            observed = _day(filing.observed_at)
            if not day or not observed or observed > today or not first <= day <= today or key in seen:
                continue
            seen.add(key)
            tag = " · Results of operations" if getattr(filing, "results_item", False) else ""
            if filing is not evidence.current and check_predates_baseline(issuer, evidence, filing.observed_at):
                tag += " · Earlier SEC check"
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
