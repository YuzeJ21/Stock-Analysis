"""Compare sales and operating margins across original 10-Ks on the same reporting basis."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_fundamentals import _source_retained
from src.holdings_portfolio_valuation import _numbers
from src.holdings_valuation import _annual
from src.online_filing_context import validated_filing_inventory
from src.online_research_context_store import _timestamp, _validate_snapshot
from src.verified_workbench_evidence import _verified_periods


_INVALID = (AttributeError, KeyError, TypeError, ValueError, OverflowError, IndexError, RecursionError)


@dataclass(frozen=True)
class SalesProgress:
    prior_usd: Decimal
    current_usd: Decimal
    growth_pct: Decimal
    prior_margin_pct: Decimal | None = None
    current_margin_pct: Decimal | None = None


def _sales_period(context):
    """Require corroborated annual sales from the exact filing and fiscal dates of diluted EPS."""
    try:
        subject = context["peer_read_through"]["subject"]
        annual = _annual(context, _utc_timestamp(context["observed_at"]))
        if (annual and annual.currency == "USD" and annual.form == "10-K"
                and _numbers(annual.facts["revenue"].value)[0] > 0
                and (annual.form, annual.accession, annual.filed, annual.start, annual.end, annual.source_url)
                == (subject["form"], subject["accession"], subject["filed"], subject["period_start"],
                    subject["period_end"], subject["filing_ref"])):
            return annual
    except _INVALID:
        return None


def sales_base(context, *, saves=(), inventory=None, now=None):
    """Historical replay uses the original context. Live drafts also reconcile retained saves."""
    period = _sales_period(context)
    if not period:
        return None
    if saves:
        checked = validated_filing_inventory(inventory, ticker=context["ticker"], expected_cik=context["sec_cik"],
                                             as_of=now)
        if (not checked or not _source_retained(period, context["filing_inventory"], checked)
                or "revenue" in _conflicting_fields(saves, checked, (period,), now)):
            return None
    return Decimal(str(period.facts["revenue"].value))


def _conflicting_fields(saves, checked, periods, cutoff):
    """An independently verified filing fact can conflict even in a save without peer prices."""
    scope = dict(profile_key="local", ticker=checked["ticker"], sec_cik=checked["sec_cik"])
    expected = {(p.accession, p.end): p for p in periods}
    conflicts = set()
    for save in saves:
        try:
            context = _validate_snapshot(save, scope=scope)["context"]
            observed = _timestamp(context["observed_at"])
            if not observed <= _timestamp(save["saved_at"]) <= cutoff:
                continue
            for other in _verified_periods(context, as_of=observed, current_only=False):
                target = expected.get((other.accession, other.end))
                if (other.kind != "annual" or not target
                        or not _source_retained(other, context["filing_inventory"], checked)):
                    continue
                for name in ("revenue", "operating_income"):
                    fact = other.facts.get(name)
                    if fact and (other.start != target.start or other.currency != target.currency
                                 or fact != target.facts.get(name)):
                        conflicts.add(name)
        except _INVALID:
            continue
    return conflicts


def sales_progress(before, after, inventory, *, saves=(), now=None):
    """After the share and filing checks, also require the new 10-K to repeat the original sales fact."""
    prior, current = _sales_period(before), _sales_period(after)
    try:
        if not prior or not current or not _same_year_interval(prior, current):
            return None
        checked = validated_filing_inventory(inventory, ticker=after["ticker"], expected_cik=after["sec_cik"],
                                             as_of=_utc_timestamp(inventory["observed_at"]))
        if (not checked or before["ticker"] != after["ticker"] or before["sec_cik"] != after["sec_cik"]
                or prior.accession == current.accession
                or not _source_retained(prior, before["filing_inventory"], checked)
                or not _source_retained(current, after["filing_inventory"], checked)):
            return None
        history = _verified_periods(after, as_of=_utc_timestamp(after["observed_at"]), current_only=False)
        matches = [p for p in history if p.kind == "annual" and p.end == prior.end]
        if len(matches) != 1 or current not in history:
            return None
        comparative = matches[0]
        old, new = prior.facts["revenue"], current.facts["revenue"]
        if (comparative.start != prior.start or comparative.currency != prior.currency
                or comparative.accession != current.accession or comparative.facts.get("revenue") != old
                or old.definition != new.definition
                or not _source_retained(comparative, after["filing_inventory"], checked)):
            return None
        conflicts = _conflicting_fields(saves, checked, (prior, comparative, current),
                                        now or _utc_timestamp(after["observed_at"]))
        if "revenue" in conflicts:
            return None
        with localcontext() as ctx:
            ctx.prec = 60
            left, right = Decimal(str(old.value)), Decimal(str(new.value))
            growth = 100 * (right - left) / left
            first = prior.facts.get("operating_income")
            last = current.facts.get("operating_income")
            if ("operating_income" in conflicts or not first or not last or first.definition != last.definition
                    or comparative.facts.get("operating_income") != first):
                return SalesProgress(left, right, growth)
            earlier, later = _numbers(first.value, last.value)
            return SalesProgress(left, right, growth, 100 * earlier / left, 100 * later / right)
    except _INVALID:
        return None
