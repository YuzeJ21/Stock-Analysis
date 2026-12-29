"""Separate changes in annual operating cash, PP&E spending and the diluted share count."""
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_operating_metrics import _metrics, _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_compensation import Awards, checked_awards, render_sensitivity
from src.holdings_drivers import checked_annual_drivers, checked_diluted_shares
from src.holdings_fundamentals import _amount, _source_retained, conflicting_facts, latest_snapshot
from src.holdings_portfolio_valuation import _numbers
from src.holdings_post_earnings import _checked_inventory
from src.holdings_scenarios import scenario_dollars
from src.online_filing_context import same_filing_metadata
from src.online_research_context_store import _validate_snapshot
from src.sec_inline_filing import _taxonomy
from src.verified_workbench_evidence import FilingPeriod, _verified_periods

_CASH = ("cash_from_operations", "capital_expenditures")
_ANNUAL = "Check the latest original 10-K and its saved annual statements."
_PRIOR = "Need one comparable preceding fiscal year without an amendment or filing gap."


@dataclass(frozen=True)
class Year:
    period: FilingPeriod
    operations: Decimal
    spending: Decimal
    shares: Decimal | None
    fact_id: str

    @property
    def cash(self):
        return self.operations - self.spending

    @property
    def per_share(self):
        return self.cash / self.shares if self.shares else None


@dataclass(frozen=True)
class Comparison:
    prior: Year
    current: Year
    awards: Awards | None = None
    award_issue: str = ""
    growth_conflicts: frozenset | None = None

    @property
    def prompt(self):
        a, b = self.prior, self.current
        if b.shares:
            movement = b.cash * a.shares - a.cash * b.shares
            if b.cash > a.cash and movement <= 0:
                return "Cash improved but cash per diluted share did not. Check the share count."
            if b.cash <= a.cash and movement > 0:
                return "The per-share figure improved without higher total cash. Check the share count."
        if b.operations > a.operations and b.cash < a.cash:
            return "Higher spending absorbed more than the operating cash gain. What should it deliver?"
        if b.operations < a.operations and b.cash > a.cash:
            return "Lower spending offset the operating cash decline. Can the business sustain that level?"
        if b.cash < 0:
            return "Spending exceeded operating cash. How was the gap funded?"
        return "Which part of the change could repeat next year?"


def _share_pair(drivers, subject, prior):
    """Only both columns of one inspected filing can establish the share basis."""
    current = checked_diluted_shares(drivers, subject)
    if not current:
        return None, None
    previous = next(r for item, r in drivers.rows if item == current)
    if not previous or previous.concept != current.concept or previous.fact_id == current.fact_id:
        return None, None
    column = replace(drivers, rows=((previous, None),), conflicted_totals=drivers.conflicted_prior_totals)
    older = checked_diluted_shares(column, dict(period_start=prior.start, period_end=prior.end))
    return (older, current) if older else (None, None)


def _disagrees(drivers, period, comparative):
    if not drivers:
        return False
    blocked = drivers.conflicted_prior_totals if comparative else drivers.conflicted_totals
    for name in _CASH:
        fact = period.facts[name]
        if fact.definition[1] in blocked:
            return True
        for pair in drivers.rows:
            item = pair[int(comparative)]
            if (item and not item.dimensions and (_taxonomy(item.concept[0]), item.concept[1]) == fact.definition
                    and (item.start, item.end, item.unit, item.value) != (period.start, period.end, "USD", fact.value)):
                return True
    return False


def annual_pair(source, checked, issuer, now):
    """Verify the direct latest annual period and its adjacent comparative before checking any measure."""
    snapshot = latest_snapshot(source)
    scope = dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik, profile_key="local")
    context = _validate_snapshot(snapshot, scope=scope)["context"]
    observed = _utc_timestamp(context["observed_at"])
    saved = context["filing_inventory"]
    anchor = checked["latest"].get("annual")
    if (not anchor or not observed <= _utc_timestamp(snapshot["saved_at"]) <= now
            or not saved["latest"].get("annual") or not same_filing_metadata(saved["latest"]["annual"], anchor)
            or anchor != original_period_filing(checked, anchor["period_end"])):
        return None, _ANNUAL
    current = [p for p in _verified_periods(context, as_of=observed, current_only=True) if p.kind == "annual"]
    if (len(current) != 1 or current[0].form != "10-K" or current[0].currency != "USD"
            or not _source_retained(current[0], saved, checked)):
        return None, _ANNUAL
    new = current[0]
    previous = [p for p in _verified_periods(context, as_of=observed, current_only=False)
                if p.kind == "annual" and _same_year_interval(p, new)]
    if len(previous) != 1:
        return None, _PRIOR
    old = previous[0]
    earlier = original_period_filing(checked, old.end)
    if (old.form != "10-K" or not _source_retained(old, saved, checked)
            or any(item["period_end"] == old.end for item in checked["periods"]["annual"]) and not earlier
            or earlier and (earlier["form"] != "10-K" or old.accession not in (earlier["accession"], new.accession)
                            or _utc_timestamp(earlier["accepted_at"]) >= _utc_timestamp(anchor["accepted_at"]))
            or not earlier and old.accession != new.accession):
        return None, _PRIOR
    return (old, new), ""


def _pair(source, checked, issuer, now):
    periods, issue = annual_pair(source, checked, issuer, now)
    if issue:
        return None, issue
    old, new = periods
    metrics = [_metrics((p,)).get("cash_generation") for p in (old, new)]
    if not all(metrics) or metrics[0].definitions != metrics[1].definitions:
        return None, "Operating cash and PP&E need matching annual definitions."
    conflicts = conflicting_facts(getattr(source, "retained", ()), checked, (old, new), now,
                                  annual_comparatives=True, independent_copies=True)
    if any(field in _CASH for _, field in conflicts):
        return None, "Saved statements disagree about cash or spending."
    return (old, new, {field for _, field in conflicts}), ""


def compare(state, issuer, source, inventory, check, coverage, revision, now):
    checked = _checked_inventory(issuer, inventory, check, coverage, now)
    if not checked or not source:
        return None, _ANNUAL
    try:
        periods, issue = _pair(source, checked, issuer, now)
        if issue:
            return None, issue
        old, new, blocked = periods
        periods = old, new
        subject = dict(ticker=issuer.ticker, sec_cik=issuer.sec_cik, form=new.form, filed=new.filed,
                       period_start=new.start, period_end=new.end, accession=new.accession, filing_ref=new.source_url)
        drivers = checked_annual_drivers(state, issuer, subject, checked, revision, now)
        if _disagrees(drivers, old, True) or _disagrees(drivers, new, False):
            return None, "The inspected document conflicts with the saved annual cash figures."
        counts = _share_pair(drivers, subject, old)
        years = []
        for period, fact in zip(periods, counts, strict=True):
            amounts = _numbers(*(period.facts[name].value for name in _CASH))
            years.append(Year(period, *amounts, Decimal(str(fact.value)) if fact else None,
                              fact.fact_id if fact else ""))
        awards, issue = checked_awards(drivers, periods, source, issuer, now)
        from src.holdings_sales_progress import _inspection_conflicts
        blocked.update(_inspection_conflicts(drivers, old, comparative_of=new))
        blocked.update(_inspection_conflicts(drivers, new))
        return Comparison(*years, awards, issue, frozenset(blocked)), ""
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None, _ANNUAL


def _break_even(st, comparison, scope):
    b = comparison.current
    if not st.checkbox("Test next year's spending budget", key=scope+"-test"):
        return
    st.caption("Enter your own assumptions in full USD. This calculation stays in the session. "
               "The target is to match the latest annual cash after PP&E.")
    budget = st.number_input("Next annual PP&E spending (USD)", min_value=0., value=None, key=scope+"-budget")
    shift = (st.number_input("Change in diluted shares (%)", value=None, key=scope+"-share-change")
             if b.shares else 0.)
    if budget is None or shift is None:
        return
    try:
        spending, change = _numbers(budget, shift)
    except ValueError as exc:
        st.warning(str(exc))
        return
    if change <= -100:
        st.warning("The assumed diluted share count must stay positive.")
        return
    with localcontext() as ctx:
        ctx.prec = 60
        total = spending + b.cash
        st.text(f"Operating cash to match the company total · {view.exact_usd(total)}")
        if b.shares:
            target = spending + b.cash * (1 + change / 100)
            st.text(f"Operating cash to match cash per diluted share · {view.exact_usd(target)}"
                    f"\nChange from last year's operating cash · {view.exact_usd(target-b.operations, signed=True)}")
        if b.cash < 0:
            st.caption("Matching a negative starting value would preserve a shortfall.")


def _detail(st, key, comparison, revision):
    a, b = comparison.prior, comparison.current
    scope = _scope("annual-reinvestment", revision, key, comparison)
    st.markdown(f"**{key[0]} · Where did the cash go?**")
    rows = []
    for label, attr in (("Operating cash", "operations"), ("PP&E spending", "spending"),
                        ("Cash after PP&E", "cash")):
        before, after = getattr(a, attr), getattr(b, attr)
        rows.append((label, view.exact_usd(before), view.exact_usd(after), view.exact_usd(after-before, signed=True)))
    if b.shares:
        rows.append(("Weighted average diluted shares", f"{a.shares:,f}", f"{b.shares:,f}", f"{b.shares-a.shares:+,f}"))
        rows.append(("Cash per diluted share", scenario_dollars(a.per_share), scenario_dollars(b.per_share),
                     scenario_dollars(b.per_share-a.per_share, signed=True)))
    st.html(view._wrap(view._table("Annual reinvestment", ("Measure", a.period.end, b.period.end, "Change"), rows)))
    st.text(comparison.prompt, width="stretch")
    if b.shares:
        effects = (("Operating cash", (b.operations-a.operations)/a.shares),
                   ("PP&E spending", (a.spending-b.spending)/a.shares),
                   ("Share count", b.cash*(a.shares-b.shares)/(a.shares*b.shares)))
        st.text("Per-share effects · " + " · ".join(f"{k} {scenario_dollars(v, signed=True)}" for k, v in effects),
                width="stretch")
        st.caption("The first two steps use the earlier share count. The last applies the later count to later "
                   "cash. Both counts use the latest inspected 10-K's presentation. A count change alone cannot "
                   "establish a buyback, split or stock compensation.")
        st.text(f"Diluted share fact IDs · {a.fact_id} → {b.fact_id}")
    else:
        st.caption("Per-share result unknown. Inspect the latest 10-K under Financials → Company operating metrics. "
                   "Both company-wide diluted share counts must match these fiscal dates in the same document.")
    st.caption("Cash after PP&E subtracts property and equipment spending from operating cash. It excludes other "
               "investments and financing. A change alone cannot establish a return on the spending.")
    for period in (a.period, b.period):
        st.link_button(f"{period.start} to {period.end} · 10-K filed {period.filed}",
                       period.source_url, key=_scope(scope, period.end))
    _break_even(st, comparison, scope)


def render_reinvestment(st, selected, profile, context, history):
    rows, available = [], {}
    for key, issuer in context["issuers"].items():
        case, issue = compare(st.session_state, issuer, context["snapshots"].get(key), context["inventories"].get(key),
                              context["checks"].get(key, {}), context["coverage"].get(key),
                              profile.revision, context["now"])
        if not case:
            rows.append((key[0], "—", "—", "—", "—", "—", issue))
            continue
        available[key] = case
        a, b = case.prior, case.current
        per_share = scenario_dollars(b.per_share-a.per_share, signed=True) if b.shares else "Unknown"
        rows.append((key[0], b.period.end, _amount(b.operations-a.operations), _amount(b.spending-a.spending),
                     _amount(b.cash-a.cash), per_share, case.prompt))
    fields = ("Holding", "Year end", "Operating cash Δ", "PP&E Δ", "Cash after PP&E Δ", "Per share Δ", "Review")
    st.html(view._wrap(view._table("Annual cash allocation across holdings", fields, rows)))
    st.caption("USD changes from the preceding fiscal year. Later filings can restate earlier figures. "
               "Select a business above for the source dates and spending test.")
    if available:
        from src.holdings_incremental_cash import annual
        annual(st, profile, context, available, selected)
    if selected in available:
        _detail(st, selected, available[selected], profile.revision)
    if available:
        render_sensitivity(st, available, profile, context, history)
    return available
