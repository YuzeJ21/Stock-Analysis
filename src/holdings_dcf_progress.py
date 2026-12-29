"""Reconcile the sales path in a saved DCF to consecutive direct quarters before the next 10-K."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_dcf_outcomes import _latest, _price, _sales
from src.holdings_drivers import checked_annual_drivers
from src.holdings_fundamentals import conflicting_facts
from src.holdings_post_earnings import _checked_inventory
from src.holdings_quarter_requirements import render_quarter
from src.holdings_remaining_sales import PartialYear, filed_sales
from src.holdings_sales_progress import _inspection_conflicts
from src.holdings_valuation import valuation_row
from src.holdings_valuation_history import _replay


@dataclass(frozen=True)
class Progress:
    saved: str
    filing: dict
    base_start: str
    base: Decimal
    year: PartialYear
    target: Decimal
    rates: tuple
    margin: float
    wacc: float
    terminal: float
    value: float

    @property
    def remaining(self):
        return max(Decimal(0), self.target - self.year.filed)

    @property
    def known(self):
        return sum(r.accepted_at <= _utc_timestamp(self.saved) for r in self.year.reports)


def price(case, rest):
    sales = _sales(float(case.year.filed + rest), case.rates[1:])
    return _price(sales, case.margin, case.wacc, case.terminal).value


def _matching_quarters(year, checked):
    ends = [report.period.end for report in year.reports]
    latest = checked["latest"]["quarterly"]
    if not latest or latest["period_end"] != ends[-1]:
        return False
    for report in year.reports:
        q = report.period
        anchor = original_period_filing(checked, q.end)
        if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != q.accession
                or anchor["source_url"] != q.source_url or _utc_timestamp(anchor["accepted_at"]) != report.accepted_at):
            return False
    return True


@dataclass(frozen=True)
class VerifiedDCF:
    saved: str
    filing: dict
    annual: object
    inputs: dict
    model: dict
    inventory: dict
    snapshot_id: str
    snapshot_sha256: str


def verified_dcf(key, saves, context, state, revision, *, saved_through=None):
    now = context["now"]
    issuer = context["issuers"][key]
    try:
        checked = _checked_inventory(issuer, context["inventories"].get(key), context["checks"].get(key, {}),
                                     context["coverage"].get(key), now)
        if key in context["incomplete"] or not checked or now - _utc_timestamp(checked["observed_at"]) > FILING_MAX_AGE:
            return None, "Refresh the filing check in Overview."
        anchor = checked["latest"]["annual"]
        if (not anchor or anchor["form"] != "10-K"
                or original_period_filing(checked, anchor["period_end"]) != anchor):
            return None, "Check the original annual 10-K."
        versions = []
        for save in saves:
            if not save["context"].get("scenario"):
                continue
            row = valuation_row(issuer, save, profile_key="local", today=now.date(), inventory=checked)
            annual = row["annual"]
            stamp = _utc_timestamp(save["saved_at"])
            # Bound model selection only. Later retained evidence can still contradict an earlier annual fact.
            if saved_through is not None and stamp is not None and stamp > saved_through:
                continue
            if (annual and annual.currency == "USD" and row["inputs"] and annual.accession == anchor["accession"]
                    and annual.source_url == anchor["source_url"] and annual.end == anchor["period_end"]
                    and _utc_timestamp(anchor["accepted_at"]) <= _utc_timestamp(save["observed_at"]) <= stamp <= now):
                versions.append((stamp, save, row))
        selected = _latest(versions)
        if not selected:
            return None, "Need one identifiable latest DCF saved against this annual filing."
        save, row = selected
        annual = row["annual"]
        subject = dict(anchor, ticker=key[0], sec_cik=key[1], filing_ref=anchor["source_url"])
        inspected = checked_annual_drivers(state, issuer, subject, checked, revision, now)
        conflicts = conflicting_facts(saves, checked, (annual,), now, annual_comparatives=True, independent_copies=True)
        if ((annual.end, "revenue") in conflicts or "revenue" in _inspection_conflicts(inspected, annual)):
            return None, "Check conflicting annual revenue amounts."
        replay = _replay(save, row)
        if not replay:
            return None, "Cannot reproduce the latest saved enterprise value."
        inputs, model = replay
        return VerifiedDCF(save["saved_at"], anchor, annual, inputs, model, checked,
                           save["snapshot_id"], save["snapshot_sha256"]), ""
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError, RecursionError):
        return None, "Could not verify the saved model and annual filing."


def year_one(case):
    rates = tuple(case.model["assumptions"]["growth_path"])
    with localcontext() as ctx:
        ctx.prec = 60
        base = Decimal(str(case.annual.facts["revenue"].value))
        target = (base * (1 + Decimal(str(rates[0])))).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    return base, target, rates


def progress_for_year(case, year):
    inputs = case.inputs
    base, target, rates = year_one(case)
    return Progress(case.saved, case.filing, case.annual.start, base, year, target, rates, inputs["fcf_margin"],
                    inputs["wacc"], inputs["terminal_growth"], case.model["enterprise_value"])


def progress(company, saves, context, state, revision):
    case, issue = verified_dcf(company.key, saves, context, state, revision)
    if not case:
        return None, issue
    try:
        try:
            year = filed_sales(company, case.annual, context["now"].date())
        except ValueError as exc:
            return None, str(exc)
        if not _matching_quarters(year, case.inventory):
            return None, "Verify all direct quarters through the latest 10-Q."
        return progress_for_year(case, year), ""
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError, RecursionError):
        return None, "Could not reconcile the annual model with the quarterly evidence."


def _detail(st, issuer, case, root, now, revision):
    token = _scope("dcf-in-year", issuer.ticker, issuer.sec_cik, case, revision)
    st.text(f"DCF saved {case.saved} · Base sales {view.exact_usd(case.base)} · "
            f"Applied growth {view.pct(100 * case.rates[0])} · Assumed fiscal end {case.year.end}", width="stretch")
    st.caption(f"{case.known} of {len(case.year.reports)} quarters were already accepted by the save time. "
               "This is a progress check. It cannot measure forecast accuracy. The assumed year ends on the "
               "anniversary of the annual close. The year-one model target is rounded to cents.")
    rows = [(q.period.start, q.period.end, view.exact_usd(Decimal(str(q.period.facts["revenue"].value))),
             "By save" if q.accepted_at <= _utc_timestamp(case.saved) else "After save") for q in case.year.reports]
    st.html(view._wrap(view._table("Filed sales in the current model year", ("Start", "End", "Sales", "SEC acceptance"), rows)))
    with st.container(horizontal=True):
        st.link_button(f"Annual base · {case.filing['period_end']}", case.filing["source_url"], key=token+"-annual")
        for q in case.year.reports:
            st.link_button(f"10-Q · {q.period.end}", q.period.source_url, key=token+q.period.end)
    if st.checkbox("Can all my remaining forecasts support this annual target?", key=token+"-all"):
        from src.holdings_sales_coverage import render
        render(st, root, case.year, case.target, now, token, model=case)
        return
    result = render_quarter(st, root, case.year, [("DCF year one", case.target-case.year.filed)], issuer, now, token)
    if not result:
        return
    bands, later = result
    scenarios = []
    for name, low, high in bands:
        first, last = price(case, low+later), price(case, high+later)
        scenarios.append((name, view.exact_usd(case.year.filed+low+later), view.exact_usd(case.year.filed+high+later),
                          view.money(first), view.money(last), view.money(first-case.value, signed=True),
                          view.money(last-case.value, signed=True)))
    cols = ("Source", "Sales at low", "Sales at high", "EV at low", "EV at high", "Low vs saved EV", "High vs saved EV")
    st.html(view._wrap(view._table("Annual DCF at next-quarter endpoints", cols, scenarios)))
    st.caption(f"Saved EV {view.money(case.value)} · FCFF margin {view.pct(case.margin*100)} · "
               f"WACC {view.pct(case.wacc*100)} · Terminal growth {view.pct(case.terminal*100)}. "
               "Only year-one sales change. Later growth rates and discount date are fixed. "
               "Low and high refer to sales. At a negative assumed margin, more sales can lower model EV.")


def render_progress(st, companies, selected, history, root, revision, context, *, profile=None, review_sources=None):
    if profile and st.checkbox("Which holdings need more sales after their latest filings?",
                               key=_scope("sales-revisions", revision)):
        from src.holdings_dcf_surprises import portfolio
        portfolio(st, companies, selected, history, root, profile, context)
        return
    available, rows = {}, []
    for key, company in companies.items():
        case, issue = progress(company, history.get(key, ()), context, st.session_state, revision)
        if issue:
            st.caption(f"{key[0]} · {issue}")
            continue
        available[key] = case
        rows.append((key[0], case.saved[:10], case.year.reports[-1].period.end, view.exact_usd(case.target),
                     view.exact_usd(case.year.filed), view.exact_usd(case.remaining)))
    if not rows:
        return
    cols = ("Company", "Model saved", "Filed through", "Year-one sales", "Reported so far", "Still needed")
    st.html(view._wrap(view._table("Sales progress against saved DCF", cols, rows)))
    st.caption("Only consecutive original 10-Qs on the annual sales definition are added. No quarter is annualized. "
               "Select a company under Inspect a business to compare its next quarter with the remaining amount.")
    if st.checkbox("Compare sales pace with the same point last year", key=_scope("sales-pace", revision)):
        from src.holdings_sales_pace import render
        render(st, available, selected, history, context, profile, root, revision)
        return
    if st.checkbox("Can cash generation still support my saved DCF?", key=_scope("cash-progress", revision)):
        from src.holdings_dcf_cash import render as cash_progress
        cash_progress(st, companies, available, context, profile, revision)
        return
    if profile and st.checkbox("Which holdings must beat my estimates in the same quarter?",
                               key=_scope("sales-overlap", revision)):
        from src.holdings_sales_overlap import render_overlap
        render_overlap(st, available, profile, root, context, review_sources)
        return
    if selected in available:
        _detail(st, context["issuers"][selected], available[selected], root, context["now"], revision)
