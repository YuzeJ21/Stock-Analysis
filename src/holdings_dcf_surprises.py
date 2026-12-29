"""Match a change in first-year DCF sales to interim quarterly surprises, without inferring intent."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, localcontext

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_research_notes import CompanyNotesScope, load_company_notes
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_review import _company
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_progress import _matching_quarters, verified_dcf, year_one
from src.holdings_fundamentals import quarter_sources
from src.holdings_intelligence import _recorded
from src.holdings_remaining_sales import filed_sales
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices
from src.holdings_valuation_memory import _label
from src.verified_workbench_evidence import _private_evidence_available


@dataclass(frozen=True)
class Revision:
    opening: Decimal
    closing: Decimal
    known: Decimal
    observations: tuple
    reported: Decimal
    expected: Decimal | None

    @property
    def implied(self):
        # Solve opening - known - expected = closing - known - reported.
        return self.reported - (self.closing - self.opening)


def reconcile(company, before, after, entries, *, unchanged_through=None):
    if unchanged_through and before != after:
        raise ValueError("A fixed target needs a single saved model.")
    start, end = _utc_timestamp(before.saved), unchanged_through or _utc_timestamp(after.saved)
    if (start >= end or before.filing != after.filing or before.annual.start != after.annual.start
            or before.annual.facts["revenue"] != after.annual.facts["revenue"]):
        raise ValueError("Both DCFs need the same original annual sales definition and figure.")
    year = filed_sales(company, after.annual, end.date())
    if not _matching_quarters(year, after.inventory):
        raise ValueError("Check each original 10-Q from the start of the fiscal year.")
    basis = after.annual.facts["revenue"].definition[1]
    known, reported, expected = Decimal(0), Decimal(0), Decimal(0)
    observations = []
    for quarter in year.reports:
        accepted = quarter.accepted_at
        if accepted in (start, end):
            raise ValueError("A filing and save share a timestamp. Their order is unknown.")
        amount = quarter.figures[basis]
        if accepted < start:
            known += amount
        elif accepted < end:
            matches = [entry for entry in entries if quarter.matches(entry) and entry.basis == basis
                       and _utc_timestamp(entry.saved_at) < start]
            entry = matches[0] if len(matches) == 1 and Decimal(matches[0].usd) >= 0 else None
            observations.append((quarter, amount, entry))
            reported += amount
            if entry and expected is not None:
                expected += Decimal(entry.usd)
            else:
                expected = None
    if not observations:
        raise ValueError("No current-year 10-Q accepted strictly between these saves.")
    return Revision(year_one(before)[1], year_one(after)[1], known, tuple(observations), reported, expected)


def _journal(st, root, key, before, after, token):
    if not st.checkbox("Read my thesis and challenges recorded between these saves", key=token+"-notes"):
        return
    try:
        entries = load_company_notes(CompanyNotesScope("local", *key), project_root=root).journal
        selected = sorted(((row, "Thesis" if row.entry_type == "thesis" else _label(row)) for row in entries
                           if _utc_timestamp(before.saved) < _recorded(row) < _utc_timestamp(after.saved)),
                          key=lambda pair: _recorded(pair[0]))
    except (OSError, ValueError, RecursionError, OverflowError):
        st.caption("Check the private journal before comparing recorded reasons.")
        return
    if not any(label for _, label in selected):
        st.caption("No matching journal entry between the two saves.")
        return
    st.caption("These are your journal entries in recording order. Timing cannot establish why you revised the DCF.")
    for row, label in selected:
        if label:
            st.text(f"{label} · {row.recorded_at}\n{row.summary}", width="stretch")


def _summary(st, case, *, fixed=False):
    usd = view.exact_usd
    delta = case.closing - case.opening
    later = case.closing - case.known - case.reported
    timing = "Filed since this save" if fixed else "Filed between saves"
    st.text(f"Year-one sales target · {usd(case.opening)} → {usd(case.closing)} "
            f"({usd(delta, signed=True)})\nFiled before the earlier save · {usd(case.known)}\n"
            f"{timing} · {usd(case.reported)}", width="stretch")
    if case.expected is None:
        st.caption("At least one exact sales forecast was missing, ambiguous or negative before the earlier save. "
                   "The combined surprise and change in remaining sales are unknown.")
        if 0 <= case.implied <= case.opening - case.known and later >= 0:
            st.text(f"An earlier forecast of {usd(case.implied)} for the intervening quarters would have kept "
                    "remaining sales unchanged. This is a hypothetical amount.", width="stretch")
        return
    earlier = case.opening - case.known - case.expected
    surprise = case.reported - case.expected
    neutral = case.opening + surprise
    if min(earlier, later) < 0:
        st.caption("Reported or assumed sales already exceed at least one annual target. A negative "
                   "remaining requirement would be misleading. Compare the signed gaps below.")
    else:
        diff = later - earlier
        label = "More sales needed" if diff > 0 else "Less sales needed" if diff < 0 else "Remaining sales unchanged"
        st.text(f"{label} · {usd(diff, signed=True)}\nQuarterly surprise · {usd(surprise, signed=True)}\n"
                f"Annual target keeping later sales unchanged · {usd(neutral)}", width="stretch")
    label = "Unchanged DCF with filed sales" if fixed else "Later DCF with filed sales"
    rows = [("Earlier DCF with my prior estimates", usd(case.opening), usd(case.expected), usd(earlier, signed=True)),
            (label, usd(case.closing), usd(case.reported), usd(later, signed=True))]
    fields = ("Comparison", "Year-one sales", "Intervening quarters", "Gap after those quarters")
    st.html(view._wrap(view._table("Sales left after the same quarters", fields, rows)))
    st.caption("Both rows subtract the same sales filed before the first save. A positive gap is sales still needed. "
               "A negative gap is a surplus. Only the first applied annual growth rate enters each target.")


def _entries(st, root):
    try:
        return forecasts.expectations(root)[0]
    except (OSError, ValueError, RecursionError):
        st.caption("Personal forecasts could not be verified. Only the filing comparison is available.")
        return ()


def render(st, root, context, key, saves, before, after, token):
    if not _private_evidence_available() or not st.checkbox(
            "Did my revised annual sales target absorb the quarterly surprise?", key=token+"-surprise"):
        return
    _journal(st, root, key, before, after, token)
    entries = _entries(st, root)
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    company = _company(context["issuers"][key], source, after.inventory, context["checks"].get(key),
                       context["coverage"].get(key), (), (), context["now"])
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            case = reconcile(company, before, after, entries)
            _summary(st, case)
    except ValueError as exc:
        st.caption(str(exc))
        return
    _sources(st, key, case, token)


def _sources(st, key, case, token):
    st.caption("Only exact quarterly sales estimates locked before the earlier DCF enter this comparison. "
               "This tests consistency. It cannot show whether the model used your estimates or the filing.")
    for report, amount, entry in case.observations:
        lock = f"{view.exact_usd(Decimal(entry.usd))} saved {entry.saved_at}" if entry else "Unknown"
        st.text(f"{report.period.start} to {report.period.end} · My estimate {lock}\n"
                f"Reported {view.exact_usd(amount)} · Accepted {report.accepted_at.isoformat()}", width="stretch")
        st.link_button(f"{key[0]} · Sales in 10-Q for {report.period.end}", report.period.source_url,
                       key=_scope(token, report.period.accession))


def _pair(company, saves, context, state, revision, entries):
    if not company.latest:
        raise ValueError("Check the latest direct quarter.")
    accepted = company.latest.accepted_at
    args = company.key, saves, context, state, revision
    latest, issue = verified_dcf(*args)
    if issue:
        raise ValueError(issue)
    stamp = _utc_timestamp(latest.saved)
    if stamp == accepted:
        raise ValueError("The save and SEC acceptance share a timestamp.")
    if stamp < accepted:
        case = reconcile(company, latest, latest, entries, unchanged_through=context["now"])
        return latest, latest, case
    earlier, issue = verified_dcf(*args, saved_through=accepted - timedelta(microseconds=1))
    if issue:
        raise ValueError("Before the latest 10-Q · " + issue)
    return earlier, latest, reconcile(company, earlier, latest, entries)


def _impact(case):
    if case.expected is None:
        return "No matched forecast", "—", "—"
    surprise = case.reported - case.expected
    change = case.closing - case.opening - surprise
    if case.opening < case.known + case.expected or case.closing < case.known + case.reported:
        return "Target exceeded", view.exact_usd(surprise, signed=True), "—"
    label = "More needed" if change > 0 else "Less needed" if change < 0 else "Unchanged"
    return label, view.exact_usd(surprise, signed=True), view.exact_usd(change, signed=True)


def portfolio(st, companies, selected, history, root, profile, context):
    if not _private_evidence_available():
        return
    entries = _entries(st, root)
    values, day = _prices(profile, context["checks"], context["now"])
    rows, details, added, fixed, unknown = [], {}, set(), set(), set()
    for key, company in companies.items():
        name = key[0]
        end = company.latest.period.end if company.latest else "—"
        try:
            with localcontext() as ctx:
                ctx.prec = 60
                before, after, case = _pair(company, history.get(key, ()), context, st.session_state,
                                            profile.revision, entries)
        except ValueError as exc:
            st.caption(f"{name} · {exc}")
            unknown.add(name)
            rows.append((name, end, "—", "—", "—", "—", "Unmeasured"))
            continue
        details[key] = before, after, case
        held = before.saved == after.saved
        label, surprise, change = _impact(case)
        if label == "More needed":
            (fixed if held else added).add(name)
        elif change == "—":
            unknown.add(name)
        rows.append((name, end, "Fixed target test" if held else "Later save", surprise,
                     view.exact_usd(case.closing - case.opening, signed=True), change, label))
    fields = ("Holding", "Latest 10-Q", "Comparison", "Surprise", "Annual target Δ", "Remaining Δ", "Finding")
    st.html(view._wrap(view._table("Sales still needed after new filings", fields, rows)))
    st.caption("For each holding, compare the last eligible DCF before the latest 10-Q with the most recent save "
               "on that annual filing. If there is no later save, the fixed target test holds the earlier annual "
               "target constant. Remaining change equals the target change less all intervening sales surprises.")
    if values and set(values) == {k[0] for k in companies}:
        def weight(names):
            return scenario_weight(stock_exposure(values, names)[1])

        st.text(f"More sales needed · Later save {weight(added)} · Fixed target test {weight(fixed)}\n"
                f"Unmeasured or target exceeded {weight(unknown)} · All stock value at {day}", width="stretch")
    else:
        st.caption("Current weights need matching checked closes and split history for all holdings.")
    if selected not in details:
        return
    before, after, case = details[selected]
    token = _scope("portfolio-sales", profile.revision, selected, before.saved, after.saved, case)
    held = before.saved == after.saved
    end = "No later save · Fixed target test" if held else f"Later DCF · {after.saved}"
    st.text(f"{selected[0]} · Earlier DCF · {before.saved}\n{end}", width="stretch")
    _summary(st, case, fixed=held)
    _sources(st, selected, case, token)
    st.link_button(f"{selected[0]} · Annual sales base for {after.filing['period_end']}", after.filing["source_url"],
                   key=token+"-annual")
    if not held:
        _journal(st, root, selected, before, after, token)
    if st.checkbox("Can all my remaining forecasts support this annual target?", key=token+"-all"):
        from src.holdings_sales_coverage import render as coverage
        try:
            year = filed_sales(companies[selected], after.annual, context["now"].date())
        except ValueError as exc:
            st.caption(str(exc))
            return
        coverage(st, root, year, case.closing, context["now"], token, entries=entries)
