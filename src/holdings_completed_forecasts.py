"""Reopen forecast comparisons after the annual model has rolled to a new fiscal year."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_dcf_outcomes import review
from src.holdings_estimate_benchmark import ClosedYear, sales_mix
from src.holdings_expectations import _direct_quarter
from src.holdings_fundamentals import quarter_sources


def _quarters(issuer, source, inventory, now, window, filing, total, definition, *, after=None):
    kind, start, end = window
    if (kind != "annual" or end != filing["period_end"]
            or any(g["form"] in ("10-Q", "10-Q/A") and (not g["period_end"] or start <= g["period_end"] <= end)
                   for g in inventory.get("metadata_gaps", ()))):
        raise ValueError
    ends = sorted(r["period_end"] for r in inventory["periods"]["quarterly"] if start <= r["period_end"] <= end)
    if len(ends) != 3:
        raise ValueError
    tag = definition[1]
    expected = _iso_date(start)
    reports = []
    for day in ends:
        original = original_period_filing(inventory, day)
        q, _ = _direct_quarter(issuer, source, inventory, now, day)
        if not original or not q:
            raise ValueError
        period = q.period
        fact = period.facts.get("revenue")
        if (original["form"] != "10-Q" or original["accession"] != period.accession
                or original["source_url"] != period.source_url or _utc_timestamp(original["accepted_at"]) != q.accepted_at
                or (after and q.accepted_at <= after) or q.accepted_at >= _utc_timestamp(filing["accepted_at"])
                or period.start != expected.isoformat() or not 70 <= (_iso_date(day)-expected).days <= 105
                or not fact or fact.definition != definition or tag in q.conflicts or fact.value < 0
                or q.figures.get(tag) != Decimal(str(fact.value))):
            raise ValueError
        reports.append(q)
        after = q.accepted_at
        expected = _iso_date(day) + timedelta(days=1)
    if (not 70 <= (_iso_date(end)-expected).days <= 105
            or sum(Fraction(q.figures[tag]) for q in reports) > total):
        raise ValueError
    return reports


def completed_scores(key, entries, saves, context, state, revision, *, paths=None):
    issuer = context["issuers"][key]
    inventory = context["inventories"].get(key)
    now, versions = context["now"], {}
    outcome, issue = review(issuer, saves, inventory, context["checks"].get(key, {}), context["coverage"].get(key),
                            now, state=state, revision=revision, revisions=versions, allow_single=True)
    if not outcome:
        return (), issue
    series = versions.get(key[0])
    if not series:
        return (), "Cannot verify the order and sales basis of the saved models."
    progress = outcome.progress
    previous, current = outcome.windows
    entries = [e for e in entries if previous[2] < e.start <= e.end <= current[2]]
    if not entries:
        return (), "No sales estimates in the latest completed year."
    try:
        source = quarter_sources({key: saves[0]}, {key: saves})[key]
        prior = _quarters(issuer, source, inventory, now, previous, outcome.old, progress.prior_usd, progress.definition)
        reports = _quarters(issuer, source, inventory, now, current, outcome.current, progress.current_usd,
                            progress.definition, after=_utc_timestamp(outcome.old["accepted_at"]))
        tag = progress.definition[1]
        rows = []
        pairs = tuple(zip(prior, reports, strict=True))
        for index, (old, q) in enumerate(pairs):
            if not _same_year_interval(old.period, q.period):
                raise ValueError
            matches = [e for e in entries if e.basis == tag and q.matches(e)]
            if len(matches) != 1 or old.figures[tag] <= 0:
                continue
            entry = matches[0]
            lock = _utc_timestamp(entry.saved_at)
            model = next((v for v in reversed(series) if _utc_timestamp(v.saved) < lock), None)
            if (not model or model.amount <= 0 or Decimal(entry.usd) < 0 or lock >= q.accepted_at
                    or old.accepted_at >= _utc_timestamp(model.saved)):
                continue
            closing = ClosedYear(outcome.current, model.amount, progress.current_usd, tuple(reports))
            item = sales_mix(entry, model.saved, outcome.old, old, q, progress.prior_usd, model.amount,
                             revision=(series[-1].amount, series[-1].saved), closing=closing)
            rows.append(replace(item, following=pairs[index+1:], preceding=pairs[:index]))
        if rows and paths is not None:
            paths[key] = (series, progress.prior_usd)
        return tuple(rows), "" if rows else "No matching sales lock after a verified model and before the 10-Q."
    except (ValueError, KeyError, AttributeError, TypeError, ArithmeticError, IndexError, RecursionError):
        return (), "Check both years for missing, disputed or noncomparable original 10-Q sales."
