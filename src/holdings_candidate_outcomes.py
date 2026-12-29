"""Test a watchlist company's filed growth against an incumbent's earlier annual DCF hurdle."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_candidate_history import _supplier
from src.holdings_concentration import stock_exposure
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_dcf_outcomes import review
from src.holdings_drivers import checked_annual_drivers, reviewed_business_groups
from src.holdings_fundamentals import conflicting_facts
from src.holdings_portfolio_valuation import _numbers
from src.holdings_post_earnings import _checked_inventory
from src.holdings_reinvestment import annual_pair
from src.holdings_research_priority import eligible
from src.holdings_sales_progress import SalesProgress, _inspection_conflicts
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices
from src.verified_workbench_evidence import _private_evidence_available


@dataclass(frozen=True)
class Business:
    sales: SalesProgress
    periods: tuple
    accepted: tuple
    conflicts: frozenset[str]

    @property
    def windows(self):
        return tuple(p.duration for p in self.periods)


def annual(issuer, record, check, now, state, revision):
    """A candidate needs no DCF or price. Never search older saves to fill a missing statement."""
    try:
        checked = _checked_inventory(issuer, record.inventory, check, record.coverage, now)
        if (not checked or not record.saves or not _private_evidence_available()
                or now - _utc_timestamp(checked["observed_at"]) > FILING_MAX_AGE):
            return None
        snapshot = record.saves[0]
        observed = _utc_timestamp(snapshot["observed_at"])
        periods, issue = annual_pair(snapshot, checked, issuer, now)
        if issue or observed > _utc_timestamp(checked["observed_at"]):
            return None
        old, new = periods
        saved = snapshot["context"]["filing_inventory"]
        dates = tuple(_supplier(p, saved, checked, observed) for p in periods)
        if not all(dates) or dates[0] > dates[1] or (dates[0] == dates[1] and old.accession != new.accession):
            return None
        subject = dict(checked["latest"]["annual"], ticker=issuer.ticker, sec_cik=issuer.sec_cik,
                       filing_ref=new.source_url)
        inspected = checked_annual_drivers(state, issuer, subject, checked, revision, now)
        conflicts = {field for _, field in conflicting_facts(record.saves, checked, periods, now,
                     annual_comparatives=True, independent_copies=True)}
        conflicts |= _inspection_conflicts(inspected, new) | _inspection_conflicts(inspected, old, comparative_of=new)
        a, b = (p.facts["revenue"] for p in periods)
        if ("revenue" in conflicts or a.definition != b.definition or a.definition[1] == "SalesRevenueGoodsNet"
                or a.value <= 0 or b.value < 0):
            return None
        with localcontext() as ctx:
            ctx.prec = 64
            start, end = _numbers(a.value, b.value)
            before, after = (p.facts.get("operating_income") for p in periods)
            left = right = None
            if (before and after and "operating_income" not in conflicts and end > 0
                    and before.definition == after.definition):
                x, y = _numbers(before.value, after.value)
                left, right = 100*x/start, 100*y/end
            sales = SalesProgress(start, end, 100*(end-start)/start, left, right, definition=a.definition)
        return Business(sales, periods, dates, frozenset(conflicts))
    except (TypeError, ValueError, KeyError, AttributeError, ArithmeticError, RecursionError, IndexError):
        return None


@dataclass(frozen=True)
class Comparison:
    target: Decimal
    holding_gap: Decimal
    candidate_gap: Decimal
    margin_gap: Decimal | None

    @property
    def status(self):
        if self.holding_gap < 0:
            return "Candidate only" if self.candidate_gap >= 0 else "Neither"
        return "Both" if self.candidate_gap >= 0 else "Holding only"


def compare(candidate, item):
    a, b = candidate.sales, item.progress
    if not item.windows or candidate.windows != item.windows or a.definition != b.definition:
        return None
    with localcontext() as ctx:
        ctx.prec = 64
        amount = (b.prior_usd * (1+Decimal(str(item.growth[0])))).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        rate = 100 * (amount-b.prior_usd) / b.prior_usd
        # Compare the ratios before dividing so an exact tie cannot fail a repeating growth rate.
        gap = 100 * (a.current_usd*b.prior_usd - a.prior_usd*amount) / (a.prior_usd*b.prior_usd)
        margin = None
        if None not in (a.current_margin_pct, a.prior_margin_pct, b.current_margin_pct, b.prior_margin_pct):
            margin = (a.current_margin_pct-a.prior_margin_pct) - (b.current_margin_pct-b.prior_margin_pct)
        return Comparison(rate, 100*(b.current_usd-amount)/b.prior_usd, gap, margin)


def _links(st, root, profile, summaries, now, checks, comparisons, token):
    if not summaries or not st.checkbox("Group these annual misses by a shared business assumption", key=token+"-links"):
        return
    values, day = _prices(profile, checks, now)
    keys = {p.identity for p in profile.positions}
    groups = reviewed_business_groups(st, root, profile, summaries, keys, now, prefix=token+"-groups",
                                     inputs=(comparisons, day, values), explanation="Check each current link. The "
                                     "candidate’s sales comparison cannot establish an independent risk exposure.")
    if not groups:
        return
    linked = {link.identity for group in groups for link in group.links}
    rows = []
    for a in dict.fromkeys(k[0] for k in comparisons):
        known = {b for b in linked if comparisons.get((a, b))}
        missed = {b for b in known if comparisons[a, b].holding_gap < 0}
        cleared = {b for b in missed if comparisons[a, b].candidate_gap >= 0}

        def describe(group):
            names = sorted(k[0] for k in group)
            return (", ".join(names) or "None") + (f" · {scenario_weight(stock_exposure(values, names)[1])}"
                                                   if values else "")
        rows.append((a[0], describe(missed), describe(cleared), describe(linked-known)))
    fields = ("Candidate", "Linked holdings below target", "Of those, candidate cleared", "No matched comparison")
    st.html(view._wrap(view._table("Annual sales hurdles across selected dependencies", fields, rows)))
    st.caption((f"Weights use all confirmed stocks at the {day} close. " if values else "Stock weights unavailable. ")
               + "Each linked holding counts once per candidate. Current links may have been recorded after the results.")


def render(st, root, profile, watchlist, selected, checks, now, scope, summaries):
    pairs = [(a, p.identity) for a in selected for p in profile.positions
             if eligible((a, p.identity), profile, watchlist)]
    if not pairs:
        return
    candidates, outcomes, records = {}, {}, dict(selected)
    for a in dict.fromkeys(a for a, _ in pairs):
        result = annual(watchlist[a][0], selected[a], checks.get(a, {}), now, st.session_state, profile.revision)
        if result:
            candidates[a] = result
        else:
            st.caption(f"{a[0]} · Need comparable USD sales in the latest checked 10-K and preceding year.")
    for b in dict.fromkeys(b for _, b in pairs):
        issuer, _, load = watchlist[b]
        record = records[b] = load()
        item, issue = review(issuer, record.saves, record.inventory, checks.get(b, {}), record.coverage, now,
                             state=st.session_state, revision=profile.revision)
        if item:
            outcomes[b] = item
        else:
            st.caption(f"{b[0]} · {issue}")
    rows, results = [], {}
    for a, b in pairs:
        result = compare(candidates[a], outcomes[b]) if a in candidates and b in outcomes else None
        results[a, b] = result
        if not result:
            reason = "Dates or definitions differ" if a in candidates and b in outcomes else "Missing evidence"
            rows.append((a[0], b[0], "—", "—", "—", "—", "—", reason))
            continue
        rows.append((a[0], b[0], outcomes[b].current["period_end"], view.pct(result.target),
                     *(view.pct(v, unit=" pp") for v in (result.holding_gap, result.candidate_gap, result.margin_gap)),
                     result.status))
    fields = ("Candidate", "Holding", "Year ended", "Growth needed", "Holding vs target", "Candidate vs target",
              "Margin change gap", "Who met it?")
    st.html(view._wrap(view._table("Candidate sales against the holding’s earlier target", fields, rows)))
    st.caption("The hurdle is the holding’s applied year-one DCF sales target rounded to cents, expressed as growth. "
               "A tie meets it. Margin change gap is the candidate’s change in operating margin minus the holding’s. "
               "Both fiscal windows and revenue definitions must match. No candidate forecast or return is inferred.")
    valid = [pair for pair, result in results.items() if result]
    if not valid:
        return
    token = _scope(scope, results, [(k, v.windows, v.accepted) for k, v in candidates.items()],
                   [(k, v.saved, v.current) for k, v in outcomes.items()])
    _links(st, root, profile, summaries, now, checks, results, token)
    if st.checkbox("Did the growth advantage hold up after the annual results?", key=token+"-follow"):
        from src.holdings_candidate_followthrough import render as follow
        follow(st, records, valid, results, candidates, outcomes, now, token)
    a, b = st.selectbox("Check the annual growth comparison", valid, format_func=lambda p: f"{p[0][0]} vs {p[1][0]}",
                        key=token+"-trace")
    business, item = candidates[a], outcomes[b]
    st.text(f"{b[0]} · DCF saved {item.saved} · Growth entered {view.pct(item.requested*100)} · "
            f"Growth applied {view.pct(item.growth[0]*100)}", width="stretch")
    for name, sales in ((a[0], business.sales), (b[0], item.progress)):
        st.text(f"{name} · Sales {view.exact_usd(sales.prior_usd)} → {view.exact_usd(sales.current_usd)} · "
                f"Growth {view.pct(sales.growth_pct)} · Operating margin "
                f"{view.pct(sales.prior_margin_pct, signed=False)} → {view.pct(sales.current_margin_pct, signed=False)}",
                width="stretch")
    st.caption("This is a retrospective comparison. Both candidate figures may come from one later 10-K. "
               "Check the acceptance dates before drawing conclusions about what was known.")
    with st.expander("Verify the annual statements"):
        for period, accepted in zip(business.periods, business.accepted, strict=True):
            st.link_button(f"{a[0]} · {period.end} · Source accepted {accepted.date()}", period.source_url,
                           key=_scope(token, a, period.end))
        for filing in (item.old, item.current):
            st.link_button(f"{b[0]} · {filing['period_end']} · Source accepted {filing['accepted_at'][:10]}",
                           filing["source_url"], key=_scope(token, b, filing["period_end"]))
