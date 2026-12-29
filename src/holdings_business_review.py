"""Compare the economics of all current holdings independently of price and forecast coverage."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_review as view
from src.company_operating_metrics import _change, _metrics
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _as_of, _change as reading_change, _confirm, _entry, _scope
from src.holdings_business_store import BusinessReading, load_readings, operating_evidence
from src.holdings_earnings_review import quarter_cells
from src.holdings_expectations import ReportedQuarter, _direct_quarter, comparable_year_ago
from src.holdings_measure_guidance import (
    ExecutionReview, _execution_hold, _side, _source, comparisons, measure_amount, render_track_record,
)
from src.holdings_post_earnings import _checked_inventory
from src.verified_workbench_evidence import _private_evidence_available


@dataclass(frozen=True)
class Measure:
    name: str
    end: str
    reading: BusinessReading | None
    review: ExecutionReview | None
    status: str

    @property
    def pending(self):
        return self.review and not self.reading and not self.review.versions[-1].withdrawn


def _status(review, series):
    if not review:
        return "No target"
    if hold := _execution_hold(review, series):
        return hold
    first, last = review.versions[0], review.versions[-1]
    amount = Decimal(review.reading.amount)
    before, after = _side(first, amount), _side(last, amount)
    if (Decimal(first.low), Decimal(first.high)) == (Decimal(last.low), Decimal(last.high)):
        return f"{before} target" if before else "Inside target"
    if not before:
        return "Inside both ranges" if not after else "Only inside original range"
    if not after:
        return "Only inside revised range"
    return f"{after} both ranges" if before == after else f"{before} original, {after.lower()} revised"


def business_measures(key, guidance, readings, now):
    """Keep the last correction even when its basis makes this quarter incomparable."""
    today = now.date().isoformat()
    series = _as_of(readings, key, today, now)
    closed = {}
    for review in comparisons(guidance, readings, key, now):
        target = review.versions[0]
        if target.end < today:
            closed.setdefault(target.metric, []).append(review)
    result = []
    for name in sorted(set(closed) | set(series)):
        reviews = closed.get(name, [])
        periods = {r.versions[0].end: r for r in reviews}
        actual = series.get(name, {})
        for end in sorted(set(periods) | actual.keys(), reverse=True):
            if end < today:
                review = periods.get(end)
                result.append(Measure(name, end, actual.get(end), review, _status(review, reviews)))
    return sorted(result, key=lambda m: m.end, reverse=True)


@dataclass(frozen=True)
class Company:
    key: tuple[str, str]
    reports: tuple
    prior: ReportedQuarter | None
    issue: str
    measures: tuple[Measure, ...]

    @property
    def latest(self):
        return self.reports[-1][1] if self.reports else None

    @property
    def focus(self):
        """Among the latest private period's measures, surface unresolved or changed outcomes first."""
        if self.measures:
            newest = [m for m in self.measures if m.end == self.measures[0].end]
            return min(newest, key=lambda m: (not m.pending, m.status in ("Inside target", "Inside both ranges"),
                                              not m.review))

    def trends(self):
        if not self.latest or not self.prior:
            return "—", "—", "—"
        past, current = (_metrics((q.period,)) for q in (self.prior, self.latest))
        if (sales := current.get("revenue")) and sales.definitions[0][1] == "SalesRevenueGoodsNet":
            return "—", "—", "—"
        return tuple(_change(current[k], past.get(k)) if k in current else "—"
                     for k in ("revenue", "operating_income_ratio", "cash_generation_ratio"))

    def next_check(self):
        return self.action()[1]

    def action(self):
        if self.focus and self.focus.pending:
            return "measure", f"Enter {self.focus.name} for {self.focus.end}"
        if self.focus and self.focus.status == "Only inside revised range":
            return "measure", "What changed after the first target?"
        if self.focus and self.focus.status == "Only inside original range":
            return "measure", "Why did the revised target miss?"
        if self.issue:
            return "coverage", self.issue
        if self.focus and self.focus.end == self.latest.period.end and self.focus.status.startswith(("Below", "Above")):
            return "measure", f"Reconcile {self.focus.name} with guidance"
        sales, margin, cash = self.trends()
        if sales.startswith("+") and margin.startswith("-"):
            return "investigate", "Why did margin fall as sales grew?"
        if margin.startswith("+") and cash.startswith("-"):
            return "cash", "Why did cash conversion lag margin?"
        if not self.measures:
            return "measure", "Choose a business driver"
        if self.focus.end < self.latest.period.end:
            return "measure", "Update operating readings"
        if "—" in (sales, margin, cash):
            return "coverage", "Check missing comparisons"
        return "measure", "Compare the driver with a second measure"


def _company(issuer, snapshot, inventory, check, status, guidance, readings, now):
    key = issuer.ticker, issuer.sec_cik
    measures = tuple(business_measures(key, guidance, readings, now))
    checked = _checked_inventory(issuer, inventory, check, status, now)
    if not checked:
        return Company(key, (), None, "Check filings in Monitor", measures)
    ends = sorted({f["period_end"] for f in checked["periods"]["quarterly"]})[-4:]
    reports = []
    for end in ends:
        original = original_period_filing(checked, end)
        report, problem = _direct_quarter(issuer, snapshot, checked, now, end)
        if report and (not original or original["accession"] != report.period.accession
                       or _utc_timestamp(original["accepted_at"]) != report.accepted_at):
            report, problem = None, "Verify the original filing."
        reports.append((end, report, problem))
    if not reports or not reports[-1][1]:
        return Company(key, tuple(reports), None, "Check the latest 10-Q", measures)
    latest = reports[-1][1]
    prior = comparable_year_ago(issuer, latest.period, snapshot, checked, now)
    if prior:
        anchor = original_period_filing(checked, prior.period.end)
        if (not anchor or anchor["accession"] != prior.period.accession
                or _utc_timestamp(anchor["accepted_at"]) != prior.accepted_at or prior.accepted_at >= latest.accepted_at):
            prior = None
    return Company(key, tuple(reports), prior, "", measures)


def _statements(st, company):
    rows, sources, previous = [], {}, None
    for end, report, problem in company.reports:
        if not report:
            st.caption(f"{end} · {problem}")
            previous = None
            continue
        rows.append((end, *quarter_cells(report, previous, include_cash=True)))
        previous = report.period
        sources[end] = previous
    if not rows:
        st.caption("No checked direct 10-Q figures. Private readings remain separate.")
        return
    columns = ("Quarter end", "Revenue", "QoQ", "Operating margin", "Change", "Net income", "PP&E", "Cash after PP&E")
    st.html(view._wrap(view._table("Direct quarterly business history", columns, rows)))
    st.caption("USD · Up to four direct 10-Qs. Sequential changes require adjacent quarters. "
               "Cash after PP&E is operating cash flow less PP&E spending. No implied fourth quarter.")
    if company.prior:
        sources[company.prior.period.end] = company.prior.period
    with st.container(horizontal=True):
        for end, period in sorted(sources.items(), reverse=True):
            st.link_button(f"10-Q · {period.start} to {end}", period.source_url, key=f"hp-business-sec-{company.key[1]}-{end}")


def _history(st, company, token, now):
    if not company.measures:
        return
    names = list(dict.fromkeys([company.focus.name, *(m.name for m in company.measures)]))
    driver = st.selectbox("Business driver", names, key=token+"-driver")
    other = [n for n in names if n != driver]
    counter = st.selectbox("Countermeasure", other, index=0, key=_scope(token, driver)) if other else None
    selected = [m for m in company.measures if m.name in (driver, counter)]
    ends = list(dict.fromkeys(m.end for m in selected))[:4]
    records = {(m.name, m.end): m for m in selected}
    rows, visible = [], []
    for end in ends:
        for name in (driver, counter) if counter else (driver,):
            m = records.get((name, end))
            if not m:
                rows.append((end, name, "—", "—", "—", "—", "No entry"))
                continue
            visible.append(m)
            target = m.review.versions if m.review else ()
            unit = target[0].unit if target else m.reading.unit
            history = [q.reading for q in selected if q.reading and q.name == name]
            rows.append((end, name, measure_amount(m.reading.amount, m.reading.unit) if m.reading else "—",
                         reading_change(m.reading, history, annual=False) if m.reading else "—",
                         f"{target[0].interval} {unit}" if target else "—",
                         f"{target[-1].interval} {unit}" if target else "—", m.status))
    st.html(view._wrap(view._table("Operating history and guidance",
                                  ("End", "Measure", "My reading", "QoQ", "First target", "Last target", "Result"), rows)))
    st.caption("Private transcriptions. A range includes both bounds. Above and below describe the amount, "
               "not whether the result is good. Check the fiscal dates and definitions before comparing measures.")
    with st.expander("Inspect operating sources and changes"):
        for i, measure in enumerate(visible):
            if measure.review:
                for n, version in enumerate(measure.review.versions):
                    _source(st, version, f"Target {n+1} · {version.interval}", f"{token}-{i}-target-{n}")
                if measure.review.previous:
                    _source(st, measure.review.previous, "Previous reading", f"{token}-{i}-prior")
            if measure.reading:
                _source(st, measure.reading, "My reading · " + measure.reading.amount, f"{token}-{i}-actual")
    render_track_record(st, [m.review for m in selected if m.name == driver and m.review], now)


def _complete(st, company, root, profile, readings, now, token, *, focused=False):
    pending = [m for m in company.measures if m.pending]
    if not pending:
        return
    initial = pending.index(company.focus)+1 if focused and company.focus in pending else 0
    choice = st.selectbox("Enter a missing operating result", [None, *range(len(pending))], key=token+"-missing", index=initial,
                          format_func=lambda i: "Choose a measure" if i is None else f"{pending[i].name} · {pending[i].end}")
    if choice is None:
        return
    try:
        current, revision = load_readings(root)
    except (OSError, ValueError, RecursionError):
        current = None
    if current != readings:
        st.warning("Readings changed. Reopen the company before entering a result.")
        return
    m = pending[choice]
    versions = m.review.versions
    guide = versions[-1]
    scope = _scope(token, revision, guide)
    st.caption(f"{company.key[0]} · {guide.start} to {guide.end} · Verify the source before saving.")
    draft = _entry(st, company.key, m.name, (), None, scope, now, guide, versions, reuse=guide)
    if draft and _confirm(st, root, scope, draft[0], profile.revision, revision, guide):
        if focused:
            st.session_state.pop("hp-next-business", None)
            st.session_state[_scope("business-review", profile.revision)] = company.key
        st.rerun()


def render_business_review(st, issuers, profile, root, now, *, checks, inventories, snapshots, coverage, history,
                           incomplete, review_sources=None, journal_rows=()):
    if not _private_evidence_available() or profile.unmatched or not profile.confirmed:
        return
    if tuple(p.identity for p in profile.positions) != tuple((i.ticker, i.sec_cik) for i in issuers):
        return
    st.subheader("Portfolio business review")
    st.caption("Compare each business with its own history. Start with operating results and check the price separately.")
    try:
        guidance, readings = operating_evidence(root, profile_revision=profile.revision)
    except (OSError, ValueError, RecursionError):
        st.warning("Private operating histories could not be verified. The filing review is still available.")
        guidance, readings = (), None
    companies = {}
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        companies[key] = _company(issuer, snapshots.get(key), inventories.get(key), checks.get(key, {}),
                                  coverage.get(key), guidance, readings or (), now)
    overview = []
    for c in companies.values():
        focus = c.focus
        label = f"{focus.name} · {focus.end} · {focus.status}" if focus else (
            "No closed measure" if readings is not None else "Unavailable")
        overview.append((c.key[0], c.latest.period.end if c.latest else "—", *c.trends(), label, c.next_check()))
    count = sum(bool(c.latest) for c in companies.values())
    pending = sum(bool(m.pending) for c in companies.values() for m in c.measures)
    st.caption(f"{count} of {len(companies)} latest direct quarters checked · {pending} operating results to enter")
    fields = ("Company", "10-Q end", "Revenue YoY", "Margin Δ", "Cash margin Δ", "Private measure", "Next check")
    st.html(view._wrap(view._table("Portfolio business review", fields, overview)))
    st.caption("Margin changes compare operating income and cash after PP&E as a share of revenue with a year "
               "earlier, in percentage points. A dash means no comparable figure. Private measures have their own dates.")
    from src.holdings_portfolio_test_ui import render_portfolio_tests

    context = dict(issuers={(i.ticker, i.sec_cik): i for i in issuers}, snapshots=snapshots, inventories=inventories,
                   checks=checks, coverage=coverage, incomplete=incomplete, now=now)
    if st.session_state.get("hp-sales-conflict"):
        from src.holdings_sales_conflicts import open_conflict
        open_conflict(st, profile, root, context, companies, history)
        return
    from src.holdings_business_route import open_check
    if open_check(st, root, profile, companies, context, readings, history, review_sources):
        return
    if st.checkbox("Ask one question across holdings", key=_scope("business-question", profile.revision)):
        from src.holdings_business_question import render_question
        render_question(st, companies, profile, context, journal_rows, root, review_sources, history=history)
    elif st.session_state.pop("hp-follow-focus", None) or st.session_state.pop("hp-overlap-focus", None):
        st.warning("The portfolio changed. Reopen the question from Daily research.")
    if st.session_state.pop("hp-investigation-saved", None):
        st.session_state[_scope("investigate", profile.revision)] = False
        st.success("Investigation saved. The original explanation and tests are fixed for your review.")
    reviewed = render_portfolio_tests(st, root, profile, **context)
    if reviewed and review_sources and st.checkbox("Compare this judgment with a watchlist company",
                                                  key=_scope("alternative", profile.revision, reviewed[0])):
        from src.holdings_research_priority_ui import compare_alternative
        _, research = review_sources(disclosures=False)
        compare_alternative(st, root, profile, *reviewed, research, checks, now)
        return
    if reviewed and review_sources and st.checkbox("Trace this judgment across holdings",
                                                  key=_scope("trace", profile.revision, reviewed[0])):
        from src.holdings_judgment_impact import render_impact
        summaries, research = review_sources()
        render_impact(st, *reviewed, profile, root, companies, context, history, summaries, research)
        return
    selected = st.selectbox("Inspect a business", tuple(companies), format_func=lambda k: k[0],
                            key=_scope("business-review", profile.revision))
    company = companies[selected]
    token = _scope("review", profile.revision, selected, company.measures)
    if history and st.checkbox("Check quarterly sales against my saved DCF", key=_scope("dcf-pace", profile.revision)):
        from src.holdings_dcf_progress import render_progress
        render_progress(st, companies, selected, history, root, profile.revision, context, profile=profile,
                        review_sources=review_sources)
        return
    if st.checkbox("Investigate a change in performance", key=_scope("investigate", profile.revision)):
        from src.holdings_investigation import investigate
        investigate(st, companies, selected, root, profile, context)
        return
    if st.checkbox("How much operating cash went to investment?", key=_scope("interim", profile.revision)):
        from src.holdings_interim_cash import render as interim_cash
        interim_cash(st, profile, companies, context,
                     review_sources if len(journal_rows) > len(companies) else None, selected=selected)
        return
    if st.checkbox("Compare annual cash and reinvestment", key=_scope("reinvestment", profile.revision)):
        from src.holdings_reinvestment import render_reinvestment
        available = render_reinvestment(st, selected, profile, context, history)
        if available and review_sources and st.checkbox("Stress spending across holdings",
                                                       key=_scope("funding", profile.revision)):
            from src.holdings_funding_stress import render_funding
            summaries, _ = review_sources()
            render_funding(st, root, profile, summaries, available, checks, now)
        return
    if st.checkbox("Compare two research dates", key=_scope("dated", profile.revision, selected)):
        from src.holdings_dated_review import render_dated_review
        issuer = next(i for i in issuers if (i.ticker, i.sec_cik) == selected)
        render_dated_review(st, issuer, profile, root, now, history)
        return
    if st.checkbox("Compare business results with the price", key=_scope("prices", profile.revision)):
        from src.holdings_business_prices import render_business_prices

        render_business_prices(st, companies, selected, issuers, profile, root, now, checks=checks,
                               inventories=inventories, history=history, coverage=coverage, context=context,
                               review_sources=review_sources)
    company_detail(st, company, root, profile, readings, now, token)


def company_detail(st, company, root, profile, readings, now, token, *, focused=False):
    selected = company.key
    st.markdown(f"**{selected[0]} · Company results**")
    _statements(st, company)
    if readings is not None:
        _history(st, company, token, now)
        _complete(st, company, root, profile, readings, now, token, focused=focused)
        st.button(f"Manage {selected[0]} measures and guidance", key=token+"-manage",
                  on_click=st.session_state.update, args=({"hp-section": "Financials",
                      "hp-business-focus": (profile.revision, selected)},))
    if company.issue or focused and company.action()[0] == "coverage":
        st.button(f"Review {selected[0]} filing coverage", key=token+"-coverage", on_click=st.session_state.update,
                  args=({"hp-research-focus": (profile.revision, selected)},))
