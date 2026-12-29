"""One current reporting status per confirmed holding, including companies with no sales forecast."""
from dataclasses import dataclass

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_dcf_progress import verified_dcf
from src.holdings_draft_benchmark import compare
from src.holdings_post_earnings import _checked_inventory
from src.holdings_reporting_window import closed_locks, readings

OPEN = "Review forecast and filing readiness across my holdings"
TITLE = "From a sales forecast to a checked result"


@dataclass(frozen=True)
class Report:
    period: tuple
    name: str
    receipt: str
    open_quarter: bool = False

    @property
    def title(self):
        return f"{self.name} · Reporting window ending {self.period[1]}"


@dataclass(frozen=True)
class Status:
    model: str
    forecast: str
    filing: str
    step: str
    target: Report | None = None
    opened: Report | None = None


def target(profile, period, name, results):
    return Report(period, name, _scope("overview-report", profile.revision, period, name, results))


def board(profile, entries, history, context, state):
    if not profile.confirmed or profile.unmatched or entries is None:
        return {}
    now = context["now"]
    day = now.date().isoformat()
    closed = closed_locks(profile, entries, now)
    windows, rows = {}, {}
    for position in profile.positions:
        key = position.identity
        saves = history.get(key)
        locks = [r for r in entries if (r.ticker, r.sec_cik) == key and r.basis in guidance._REVENUE
                 and _utc_timestamp(r.saved_at) <= now]
        checked = None
        if key in context["issuers"] and key not in context["incomplete"]:
            checked = _checked_inventory(context["issuers"][key], context["inventories"].get(key),
                                         context["checks"].get(key, {}), context["coverage"].get(key), now)
        latest = max((e.end for e in locks), default="None")
        if not checked or now-_utc_timestamp(checked["observed_at"]) > FILING_MAX_AGE:
            rows[key] = Status("Unverified", latest, "Check incomplete", "Refresh filing check")
            continue
        annual = checked["latest"]["annual"]
        if not annual or annual["form"] != "10-K" or not saves:
            rows[key] = Status("Unavailable", latest, "Need statements", "Review annual filing")
            continue
        case, _ = verified_dcf(key, saves, context, state, profile.revision)
        model = case.saved[:10] if case else "Unverified"
        current = [r for r in locks if r.start > annual["period_end"]]
        future = sorted((e.start, e.end) for e in current if e.end > day)
        open_period = None
        if future:
            matches = [r for r in current if (r.start, r.end) == future[0]]
            if len(matches) == 1:
                active = compare(profile, entries, matches[0], context, state, saves, at_lock=True)
                if active:
                    fingerprint = _scope(profile.revision, key, matches[0], active)
                    open_period = Report(future[0], key[0], fingerprint, open_quarter=True)
        past = [r for r in current if r.end <= day]
        if not past:
            step = ("Compare open forecast" if open_period else "Check the open lock" if future
                    else "Prepare a forecast" if case else "Save a verified DCF")
            rows[key] = Status(model, latest, "No closed lock on this base", step, opened=open_period)
            continue
        last = max(r.end for r in past)
        matches = [r for r in past if r.end == last]
        if last == day or len(matches) != 1:
            label = "Closing today" if last == day else "Multiple locks"
            rows[key] = Status(model, latest, label, "Check forecast dates", opened=open_period)
            continue
        entry, = matches
        period = entry.start, entry.end
        if period not in windows:
            windows[period] = readings(profile, closed, period, context, history, state)
        results = windows[period]
        item = results.get(key)
        if item:
            label = "Reported" if item.result else "No 10-Q at check"
            step = "Reconcile reported sales" if item.result else "Review pending estimate"
            link = target(profile, period, key[0], results)
        else:
            label = "Unscored"
            step = "Check pre-lock DCF and filings"
            link = None
        rows[key] = Status(model, latest, last+" · "+label, step, link, open_period)
    return rows


def render(st, profile, entries, history, context):
    if (not profile.confirmed or profile.unmatched or entries is None
            or not st.checkbox(OPEN, key="hp-forecast-board")):
        return
    rows = board(profile, entries, history, context, st.session_state)
    if not rows:
        return
    cells = [(key[0], row.model, row.forecast, row.filing, row.step) for key, row in rows.items()]
    fields = ("Holding", "Verified DCF saved", "Latest sales lock ends", "Latest closed on current base", "Next check")
    st.html(view._wrap(view._table(TITLE, fields, cells)))
    st.caption("The DCF date is the latest verified save on the checked 10-K. Each forecast comparison uses the "
               "model available before its own lock. A missing model or incomplete check cannot establish that a "
               "filing is pending. No price history is needed.")
    scope = _scope("board", profile.revision, rows)
    key = st.selectbox("Continue research for", tuple(rows), format_func=lambda k: k[0], key=scope+"-name")
    row, ticker = rows[key], key[0]
    if row.step == "Refresh filing check":
        st.caption("Review filing coverage in Overview. Refresh the portfolio checks before scoring this company.")
    if row.step == "Check pre-lock DCF and filings":
        st.caption("Check the model saved before this lock and its matching quarterly statements. A new model "
                   "cannot replace a missing historical save.")
    with st.container(horizontal=True):
        if row.target:
            st.button("Review "+ticker+" · "+row.target.period[1], key=scope+"-report",
                      on_click=st.session_state.update, args=({"hp-section": "Valuation",
                                                               "hp-reporting-review": row.target},))
        if row.opened:
            st.button("Compare open "+ticker+" forecast", key=scope+"-open", on_click=st.session_state.update,
                      args=({"hp-section": "Valuation", "hp-reporting-review": row.opened},))
        st.button(ticker+" · Forecasts", key=scope+"-draft", on_click=st.session_state.update,
                  args=({"hp-section": "Financials", "hp-expectations": True, "hp-expectation-issuer": key},))
        st.button(ticker+" · Valuation", key=scope+"-dcf", on_click=st.session_state.update,
                  args=({"hp-section": "Valuation", "holdings-valuation:local:company": ticker},))
