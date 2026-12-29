"""Compare sales and operating margins across original 10-Ks on the same reporting basis."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_fundamentals import _source_retained, conflicting_facts
from src.holdings_portfolio_valuation import _numbers
from src.holdings_valuation import _annual
from src.online_filing_context import validated_filing_inventory
from src.sec_inline_filing import _taxonomy
from src.verified_workbench_evidence import _verified_periods


_INVALID = (AttributeError, KeyError, TypeError, ValueError, OverflowError, IndexError, RecursionError)


@dataclass(frozen=True)
class SalesProgress:
    prior_usd: Decimal
    current_usd: Decimal
    growth_pct: Decimal
    prior_margin_pct: Decimal | None = None
    current_margin_pct: Decimal | None = None
    periods: int = 1
    definition: tuple[str, str] | None = None

    @property
    def annual_growth_pct(self):
        if self.periods == 1:
            return self.growth_pct
        with localcontext() as ctx:
            ctx.prec = 60
            return 100 * ((self.current_usd / self.prior_usd) ** (Decimal(1) / self.periods) - 1)


def sales_path(path, inventory, *, saves, now, inspected=None):
    """Reconcile every adjacent 10-K on the verified EPS path before comparing the endpoints."""
    links = []
    for left, right in zip(path, path[1:]):
        link = sales_progress(left, right, inventory, saves=saves, now=now, inspected=inspected)
        if not link or (links and (links[-1].current_usd != link.prior_usd
                                   or links[-1].definition != link.definition)):
            return None
        links.append(link)
    if len(links) < 2:
        return links[0] if links else None
    first, last = links[0], links[-1]
    margins = all(link.prior_margin_pct is not None and link.current_margin_pct is not None for link in links)
    with localcontext() as ctx:
        ctx.prec = 60
        growth = 100 * (last.current_usd - first.prior_usd) / first.prior_usd
    return SalesProgress(first.prior_usd, last.current_usd, growth,
                         first.prior_margin_pct if margins else None, last.current_margin_pct if margins else None,
                         len(links), first.definition)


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


def _inspection_conflicts(inspected, period, *, comparative_of=None):
    """A matching inspected tag can dispute a saved figure but never fill in a missing one."""
    # An original 10-K and the later 10-K repeating its figures have different source URLs.
    comparative = comparative_of is not None
    document = comparative_of if comparative else period
    if not inspected or inspected.source != document.source_url:
        return set()
    blocked = inspected.conflicted_prior_totals if comparative else inspected.conflicted_totals
    rows = [prior if comparative else current for current, prior in inspected.rows]
    conflicts = set()
    for field in ("revenue", "operating_income"):
        fact = period.facts.get(field)
        if not fact or fact.definition[0] != "us-gaap":
            continue
        if fact.definition[1] in blocked or any(
                row and not row.dimensions and (row.start, row.end, row.unit) == (period.start, period.end, period.currency)
                and (_taxonomy(row.concept[0]), row.concept[1]) == fact.definition and row.value != fact.value
                for row in rows):
            conflicts.add(field)
    return conflicts


def sales_base(context, *, saves=(), inventory=None, now=None, inspected=None):
    """Historical replay uses the original context. Live drafts also reconcile retained saves."""
    period = _sales_period(context)
    if not period or "revenue" in _inspection_conflicts(inspected, period):
        return None
    if saves:
        checked = validated_filing_inventory(inventory, ticker=context["ticker"], expected_cik=context["sec_cik"],
                                             as_of=now)
        if (not checked or not _source_retained(period, context["filing_inventory"], checked)
                or "revenue" in _conflicting_fields(saves, checked, (period,), now)):
            return None
    return Decimal(str(period.facts["revenue"].value))


def _conflicting_fields(saves, checked, periods, cutoff):
    return {name for _, name in conflicting_facts(saves, checked, periods, cutoff, annual_comparatives=True)}


def sales_progress(before, after, inventory, *, saves=(), now=None, inspected=None):
    """After the share and filing checks, also require the new 10-K to repeat the original sales fact."""
    prior, current = _sales_period(before), _sales_period(after)
    return compare_sales_periods(prior, current, before, after, inventory, saves=saves, now=now, inspected=inspected)


def compare_sales_periods(prior, current, before, after, inventory, *, saves, now, inspected):
    """Reconcile two independently checked annual periods, including the later comparative."""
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
        conflicts.update(_inspection_conflicts(inspected, current))
        conflicts.update(_inspection_conflicts(inspected, comparative, comparative_of=current))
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
                return SalesProgress(left, right, growth, definition=new.definition)
            earlier, later = _numbers(first.value, last.value)
            return SalesProgress(left, right, growth, 100 * earlier / left, 100 * later / right,
                                 definition=new.definition)
    except _INVALID:
        return None
