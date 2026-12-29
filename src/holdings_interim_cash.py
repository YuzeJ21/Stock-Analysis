"""Review cash absorbed by investment without creating implied quarters or a sales denominator."""
from dataclasses import dataclass, replace
from decimal import Decimal

from src import holdings_review as view
from src.company_operating_metrics import _metrics, _same_year_interval
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_fundamentals import _source_retained, latest_snapshot
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices, ask_about_results
from src.online_research_context_store import _validate_snapshot
from src.providers.sec_companyfacts import SEC_COMPANYFACTS_URL
from src.verified_workbench_evidence import FilingPeriod, _direct_facts, _verified_periods

_CASH = ("cash_from_operations", "capital_expenditures")
_ERRORS = (AttributeError, ValueError, TypeError, KeyError, OverflowError, RecursionError)


@dataclass(frozen=True)
class Interim:
    period: FilingPeriod
    operations: Decimal
    spending: Decimal

    @property
    def remaining(self):
        return self.operations - self.spending

    @property
    def share(self):
        return self.spending * 100 / self.operations if self.operations > 0 else None

    @property
    def observation(self):
        return (f"{self.period.start} to {self.period.end} · Operating cash {view.exact_usd(self.operations)} · "
                f"PP&E spending {view.exact_usd(self.spending)} · Cash after PP&E {view.exact_usd(self.remaining)}")

    def above(self, limit):
        return self.operations > 0 and self.spending * 100 > self.operations * limit


def _fields(snapshot, key, checked, now):
    """Use the verified direct filing as an anchor only. Verify each cumulative fact on its own dates."""
    scope = dict(ticker=key[0], sec_cik=key[1], profile_key="local")
    context = _validate_snapshot(snapshot, scope=scope)["context"]
    observed = _utc_timestamp(context["observed_at"])
    if not observed <= _utc_timestamp(snapshot["saved_at"]) <= now:
        return {}
    url = SEC_COMPANYFACTS_URL.format(cik=key[1])
    result = {}
    for p in _verified_periods(context, as_of=observed, current_only=False):
        if (p.kind != "quarterly" or p.form != "10-Q" or p.currency != "USD"
                or not _source_retained(p, context["filing_inventory"], checked)):
            continue
        anchor = original_period_filing(checked, p.end)
        if not anchor or anchor["accession"] != p.accession or anchor["source_url"] != p.source_url:
            continue
        keys = ("kind", "period_start", "period_end", "accession", "filed", "form", "currency")
        rows = [r for r in context["business_trend"]["periods"]
                if tuple(r.get(k) for k in keys) == (*p.duration, p.accession, p.filed, p.form, p.currency)]
        if len(rows) != 1:
            continue
        row = rows[0]
        for name in _CASH:
            field = row.get("cumulative_fields", {}).get(name)
            if not field:
                continue
            start = _iso_date(field["period_start"])
            if not start or not start < _iso_date(p.start):
                continue
            days = (_iso_date(p.end) - start).days
            if not 105 < days <= 320:
                continue
            cumulative = dict(row, period_start=start.isoformat(), fields={name: field})
            fact = _direct_facts(cumulative, url, _utc_timestamp(p.observed_at)).get(name)
            if fact:
                result[p.end, p.accession, name] = start.isoformat(), fact
    return result


def _period(report, facts, disputed):
    if not report:
        return None
    p = report.period
    keys = [(p.end, p.accession, name) for name in _CASH]
    if any(k not in facts or k in disputed for k in keys):
        return None
    if len({facts[k][0] for k in keys}) != 1:
        return None
    period = replace(p, kind="cumulative", start=facts[keys[0]][0], facts={k[2]: facts[k][1] for k in keys})
    if "cash_generation" not in _metrics((period,)):
        return None
    return Interim(period, *(Decimal(str(period.facts[name].value)) for name in _CASH))


def review(company, source, checked, now):
    if not source or not checked or not company.latest:
        return None, None
    anchor = original_period_filing(checked, company.latest.period.end)
    if not anchor or checked["latest"].get("quarterly") != anchor:
        return None, None
    try:
        latest = _fields(latest_snapshot(source), company.key, checked, now)
    except _ERRORS:
        return None, None
    disputed = set()
    for saved in getattr(source, "retained", ()):
        try:
            other = _fields(saved, company.key, checked, now)
        except _ERRORS:
            continue
        disputed.update(k for k in latest.keys() & other.keys() if latest[k] != other[k])
    new = _period(company.latest, latest, disputed)
    old = _period(company.prior, latest, disputed)
    if (not new or not old or not _same_year_interval(old.period, new.period)
            or any(old.period.facts[k].definition != new.period.facts[k].definition for k in _CASH)):
        old = None
    return new, old


def _bridge(st, results):
    rows = []
    for (name, _), (new, old) in results.items():
        if old:
            changes = new.operations-old.operations, old.spending-new.spending, new.remaining-old.remaining
            label = ("Spending outweighed cash growth" if changes[0] > 0 > changes[2] else
                     "Lower spending offset weaker cash" if changes[0] < 0 < changes[2] else "—")
            rows.append((name, old.period.end, new.period.end, *(view.exact_usd(d, signed=True) for d in changes), label))
    if rows:
        fields = ("Holding", "Earlier end", "Latest end", "Operations effect", "Spending effect", "Net change", "Review")
        st.html(view._wrap(view._table("Changes in cumulative cash after PP&E", fields, rows)))
        st.caption("Compare matching cumulative windows one year apart. Spending increases reduce cash after PP&E. "
                   "Check investment timing and working capital before assuming the change will persist.")


def render(st, profile, companies, context, review_sources=None, *, selected=None):
    results = {k: review(c, context["snapshots"].get(k), context["inventories"].get(k), context["now"])
               if k not in context["incomplete"] else (None, None) for k, c in companies.items()}
    st.caption("Each company’s latest checked 10-Q · Cumulative figures cover the dates shown, which can "
               "differ across companies. The start may differ from the fiscal year boundary. "
               "Cash after PP&E equals operating cash less spending on property, plant and equipment. "
               "This view never subtracts filings to infer quarters or annualizes the amounts.")
    rows = []
    for (name, _), (new, _) in results.items():
        if new:
            rows.append((name, new.period.start, new.period.end, view.exact_usd(new.operations),
                         view.exact_usd(new.spending), view.exact_usd(new.remaining), view.pct(new.share, signed=False)))
        else:
            rows.append((name, "—", "—", "—", "—", "—", "Unknown"))
    fields = ("Holding", "From", "Through", "Operating cash", "PP&E", "Cash after PP&E", "PP&E / operating cash")
    st.html(view._wrap(view._table("Cumulative investment by holding", fields, rows)))
    if not any(new for new, _ in results.values()):
        st.caption("Need comparable cumulative operating cash and PP&E in the same saved original 10-Q.")
        return
    _bridge(st, results)
    token = _scope("interim-cash", profile.revision, results)
    if selected in results:
        from src.holdings_interim_growth import render as growth
        growth(st, profile, context, results, selected, token)
    limit = st.number_input("Review PP&E above this share of operating cash (%)", min_value=0, max_value=1000,
                            value=100, step=5, key=token+"-limit")
    groups = {name: [] for name in ("Above limit", "At or below", "Nonpositive operating cash", "Unknown")}
    available = {}
    for key, (new, old) in results.items():
        name = key[0]
        group = ("Unknown" if not new else "Nonpositive operating cash" if new.operations <= 0
                 else "Above limit" if new.above(limit) else "At or below")
        groups[group].append(name)
        if new:
            available[name] = new, old, companies[key].latest.accepted_at.date()
    values, day = _prices(profile, context["checks"], context["now"])
    rows = [(group, ", ".join(names) or "—", scenario_weight(stock_exposure(values, names)[1]) if values else "—")
            for group, names in groups.items()]
    st.html(view._wrap(view._table("Stock exposure to cumulative spending", ("Review", "Holdings", "Stock weight"), rows)))
    st.caption((f"All confirmed stocks at the {day} close. " if values else "Weights need all checked closes. ")
               + "The review uses unrounded amounts. Nonpositive operating cash has no spending ratio. "
               "Unknown includes missing, disputed or unmatched periods.")
    for name, (new, old, _) in available.items():
        with st.expander(f"Check cumulative figures · {name}"):
            for item in (old, new):
                if item:
                    st.text(item.observation, width="stretch")
                    st.link_button(f"{name} · Cumulative 10-Q · {item.period.end}", item.period.source_url,
                                   key=_scope(token, name, item.period.end))
    if review_sources and st.checkbox("Would a watchlist company reduce exposure in both periods?",
                                      key=token+"-watchlist"):
        from src.holdings_investment_candidates import compare
        _, watchlist = review_sources(disclosures=False)
        compare(st, profile, results, watchlist, context, values, day, limit, token)
    picked = st.multiselect("Cumulative results to question on this Mac", list(available), key=token+"-pick",
                            max_selections=4)
    if not picked or any(name not in available for name in picked):
        return
    labels = dict(zip("ABCD", picked))
    passages = {}
    for code, name in labels.items():
        new, old, day = available[name]
        text = "\n".join(item.observation for item in (old, new) if item)
        passages[code] = day, text, ""
        st.text(f"{code} · {name} · Latest acceptance {day} UTC\n{text}", width="stretch")
    st.caption("Only the selected cash figures and dates labeled by letter, plus your two explanations, "
               "go to Apple’s on-device model on request. The model can abstain.")
    ask_about_results(st, _scope(token, picked), passages, labels, "My explanation for these cash changes",
                      "Ask this Mac about cash after investment", "hp-interim-cash-question")
