"""Bring a verified gap between the annual DCF and all remaining sales ranges to Daily."""
from dataclasses import dataclass

from src import holdings_expectations as forecasts
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_review import _company
from src.holdings_dcf_progress import progress
from src.holdings_sales_coverage import coverage, render

_FOCUS = "hp-sales-conflict"


@dataclass(frozen=True)
class Conflict:
    key: tuple
    through: str
    evidence: str

    @property
    def reason(self):
        return f"Even my highest remaining quarterly sales estimates fall short of the DCF for {self.through}."

    @property
    def label(self):
        return f"Review {self.key[0]} sales gap · {self.through}"

    def route(self, sheet):
        return {"hp-section": "Business review", _FOCUS: (sheet, self)}


def _conflict(key, model, entries, now):
    try:
        case = coverage(model.year, entries, model.target, now)
    except ValueError:
        return
    if (case.highs is None or case.highs >= case.required
            or any(_iso_date(row.end) <= now.date() for row in case.entries)):
        return
    # Refresh times are not changed facts. Reopen on a new save, changed forecast or changed original report.
    reports = tuple((r.period.start, r.period.end, r.period.accession, r.period.source_url, r.accepted_at,
                     r.period.facts["revenue"]) for r in model.year.reports)
    ticket = _scope("sales-gap", key, model.saved, model.filing, model.base, model.target, model.rates,
                    model.margin, model.wacc, model.terminal, model.value, reports, case)
    return Conflict(key, str(model.year.end), ticket)


def daily_conflicts(profile, context, history, state, entries):
    now = context["now"]
    eligible = {(e.ticker, e.sec_cik) for e in entries if e.low_usd and e.basis not in forecasts._INCOME
                and _utc_timestamp(e.saved_at) <= now and _iso_date(e.end) > now.date()}
    for p in profile.positions:
        key = p.identity
        if key not in eligible or key in context["incomplete"] or key not in context["issuers"]:
            continue
        saves = history.get(key, ())
        if not any(s.get("context", {}).get("scenario") for s in saves):
            continue
        company = _company(context["issuers"][key], context["snapshots"].get(key), context["inventories"].get(key),
                           context["checks"].get(key), context["coverage"].get(key), (), (), now)
        model, _ = progress(company, saves, context, state, profile.revision)
        if model and (cue := _conflict(key, model, entries, now)):
            yield cue


def open_conflict(st, profile, root, context, companies, history):
    sheet, requested = st.session_state[_FOCUS]
    st.button("Back to business overview", key="hp-close-sales", on_click=st.session_state.pop,
              args=(_FOCUS, None))
    key = requested.key
    model = None
    if sheet == profile.revision and key in companies and history and key not in context["incomplete"]:
        model, _ = progress(companies[key], history.get(key, ()), context, st.session_state, sheet)
    try:
        entries = forecasts.expectations(root)[0] if model else ()
    except (OSError, ValueError, RecursionError):
        entries = ()
    if not model or _conflict(key, model, entries, context["now"]) != requested:
        st.warning("The filing, forecast, model or holding changed. Reopen the current sales comparison from Daily.")
        return
    st.text(f"{key[0]} · {requested.reason}\nDCF saved {model.saved}", width="stretch")
    st.link_button(f"{key[0]} · Annual sales base", model.filing["source_url"], key=requested.evidence+"-base")
    for report in model.year.reports:
        st.link_button(f"{key[0]} · 10-Q for {report.period.end}", report.period.source_url,
                       key=requested.evidence+report.period.end)
    render(st, root, model.year, model.target, context["now"], requested.evidence, model=model, entries=entries)
