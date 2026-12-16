"""Compare owner-defined USD boundaries with qualified annual SEC observations."""

from dataclasses import dataclass
from datetime import timezone
from decimal import Decimal
import re

from src.company_sec_online_preview import _iso_date
from src.research_thesis_journal import JournalEntry, _parse_timestamp
from src.sec_research_review import FIELDS, compare_reviews
from src.sec_review_disposition import valid_disposition_scope

OWNER_SOURCE = "Owner-defined annual threshold"
DIRECTIONS = {"at_least": "At least", "at_most": "At most"}


@dataclass(frozen=True)
class AnnualCheck:
    entry: JournalEntry
    metric: str
    test: str
    bound: Decimal
    previous: Decimal | None
    current: Decimal | None
    status: str
    retrospective: bool


def annual_reference(metric, period, test, amount):
    """Use the existing journal source reference so previous records need no migration."""
    if metric not in FIELDS or test not in DIRECTIONS:
        raise ValueError("Select an annual metric and comparison")
    if not _iso_date(period):
        raise ValueError("Enter a valid fiscal year end as YYYY-MM-DD")
    if not re.fullmatch(r"-?[0-9]{1,20}(?:\.[0-9]{1,2})?", amount):
        raise ValueError("Enter the threshold in USD with at most two decimal places and no separators")
    return f"annual-usd:{metric}:{period}:{test}:{amount}"


def annual_values(reference):
    _, metric, period, test, amount = reference.split(":")
    if annual_reference(metric, period, test, amount) != reference:
        raise ValueError("Invalid saved threshold")
    return metric, period, test, Decimal(amount)


def _amount(packet, metric):
    return next((Decimal(str(row["value"])) for row in packet["fields"] if row["field"] == metric), None)


def annual_checks(state, sec_cik, before, after):
    """Check only the latest boundary per field within the active thesis revision."""
    if not state.current_thesis or not valid_disposition_scope(state.ticker, sec_cik):
        return ()
    if any(packet["profile_key"] != state.profile_key or packet["ticker"] != state.ticker
           or packet["sec_cik"] != sec_cik for packet in (before, after) if packet is not None):
        return ()
    selected = {}
    observed = _parse_timestamp("as_of", state.as_of)
    for entry in reversed(state.entries):
        if entry.entry_id == state.current_thesis.entry_id:
            break
        if (entry.entry_type != "assumption" or entry.source != OWNER_SOURCE
                or entry.thesis_id != state.current_thesis.thesis_id):
            continue
        recorded = _parse_timestamp("recorded_at", entry.recorded_at)
        if recorded > observed:
            continue
        metric, period, test, bound = annual_values(entry.source_ref)
        if period == after["period_end"] and metric not in selected:
            retrospective = recorded.astimezone(timezone.utc).date() >= _iso_date(after["filing_date"])
            selected[metric] = entry, test, bound, retrospective
    if not selected:
        return ()
    comparison = compare_reviews(before, after)
    gaps = {gap["field"] for gap in comparison["gaps"] if gap["reason"] != "baseline_missing"}
    if any(_parse_timestamp("saved_at", p["saved_at"]) > observed for p in (before, after) if p):
        gaps.add("all")
    if before:
        order = [(_parse_timestamp("saved_at", p["saved_at"]), p["receipt_id"]) for p in (before, after)]
        if order[0] >= order[1]:
            gaps.add("all")
    rows = []
    for metric, (entry, test, bound, retrospective) in selected.items():
        previous = current = None
        status = "Held"
        if comparison["status"] != "withheld" and not {"all", metric}.intersection(gaps):
            current = _amount(after, metric)
            previous = _amount(before, metric) if before is not None else None
            if current is not None:
                if test == "at_least" and current < bound:
                    status = "Below minimum"
                elif test == "at_most" and current > bound:
                    status = "Above maximum"
                else:
                    status = "Within threshold"
        rows.append(AnnualCheck(entry, metric, test, bound, previous, current, status, retrospective))
    return tuple(rows)
