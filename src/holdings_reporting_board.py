"""One current reporting status per confirmed holding, including companies with no sales forecast."""
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from src import holdings_guidance as guidance, holdings_profit_test as profit, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_dcf_progress import verified_dcf
from src.holdings_draft_benchmark import compare
from src.holdings_post_earnings import _checked_inventory
from src.holdings_reporting_window import classify, closed_locks, readings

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
class Finding:
    sales: str
    operating: str
    rule: str
    accepted: datetime

    @property
    def opposite(self):
        return {self.sales, self.operating} == {"Above both", "Below both"}

    @property
    def priority(self):
        if self.rule == "Triggered":
            return 0
        return 1 if self.opposite else 2


def _side(first, second):
    return "Above both" if min(first, second) > 0 else "Below both" if max(first, second) < 0 else "Mixed or tied"


def finding(item, checked):
    latest = checked["latest"].get("quarterly")
    score = item.result
    if (not score or not latest or latest["accession"] != score.report.period.accession
            or latest["period_end"] != item.entry.end or latest["form"] != "10-Q"
            or any(not r["period_end"] or r["period_end"] >= item.entry.end for r in checked.get("metadata_gaps", ()))):
        return
    actual = Fraction(score.actual)
    sales = _side(actual-Fraction(item.entry.usd), actual-score.original)
    case = profit.measure(score)
    operating = _side(case.gap(case.mine), case.gap(case.model)) if case else "—"
    rule = {True: "Triggered", False: "Quiet", None: "No rule"}[item.entry.test_result(actual)]
    return Finding(sales, operating, rule, item.stamp)


@dataclass(frozen=True)
class Status:
    model: str
    forecast: str
    filing: str
    step: str
    target: Report | None = None
    opened: Report | None = None
    outcome: Finding | None = None


def target(profile, period, name, results):
    return Report(period, name, _scope("overview-report", profile.revision, period, name, results))


def board(profile, entries, history, context, state):
    if not profile.confirmed or profile.unmatched or entries is None:
        return {}
    now = context["now"]
    day = now.date().isoformat()
    closed = closed_locks(profile, entries, now)
    windows, rows = {}, {}
    members = dict.fromkeys(p.identity for p in profile.positions)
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
            results = readings(profile, closed, period, context, history, state)
            windows[period] = results, classify(members, results)["Unscored"]
        results, unknown = windows[period]
        item = results.get(key)
        outcome = None
        if item and key[0] in unknown:
            label, step, link = "Earlier filing check", "Refresh filing check", None
        elif item:
            label = "Reported" if item.result else "No 10-Q at check"
            step = "Reconcile reported sales" if item.result else "Review pending estimate"
            outcome = finding(item, checked)
            if item.result and not outcome:
                label = "Reported · check newer filings"
            link = target(profile, period, key[0], results)
        else:
            label = "Unscored"
            step = "Check pre-lock DCF and filings"
            link = None
        rows[key] = Status(model, latest, last+" · "+label, step, link, open_period, outcome)
    return rows


def _first(st, rows, profile, context):
    ready = {key: row.outcome for key, row in rows.items() if row.outcome}
    flags = [key for key, result in ready.items() if result.priority < 2]
    if not flags:
        return 0
    from src.holdings_concentration import stock_exposure
    from src.holdings_scenarios import scenario_weight
    from src.holdings_shared_theses import _prices
    first = min(flags, key=lambda k: (ready[k].priority, -ready[k].accepted.timestamp(), k))
    values, day = _prices(profile, context["checks"], context["now"])
    weight = (" · "+scenario_weight(stock_exposure(values, {k[0] for k in flags})[1])+f" of stocks at {day}"
              if values else "")
    st.text(f"Review first · {first[0]} · "+("Your sales rule triggered" if ready[first].priority == 0 else
            "Sales and operating profit point in opposite directions")+
            f"\nTriggered rules or opposing results · {', '.join(k[0] for k in flags)}{weight}", width="stretch")
    st.caption("Your triggered rules come first, followed by opposing results, newest filing first within "
               "each group. Each holding counts once. Unmeasured stocks stay in the weight denominator.")
    return tuple(rows).index(first)


def render(st, profile, entries, history, context):
    if (not profile.confirmed or profile.unmatched or entries is None
            or not st.checkbox(OPEN, key="hp-forecast-board")):
        return
    rows = board(profile, entries, history, context, st.session_state)
    if not rows:
        return
    first = _first(st, rows, profile, context)
    cells = []
    for key, row in rows.items():
        result = row.outcome
        facts = (result.sales, result.operating, result.rule) if result else ("—",)*3
        cells.append((key[0], row.model, row.forecast, row.filing, *facts, row.step))
    fields = ("Holding", "Verified DCF saved", "Latest sales lock ends", "Latest closed on current base",
              "Sales", "Operating profit", "Review rule", "Next check")
    st.html(view._wrap(view._table(TITLE, fields, cells)))
    st.caption("Sales are compared with your lock and the original DCF mix. Operating profit is compared with "
               "those two amounts at the prior year’s quarterly operating margin. Only a matching latest 10-Q "
               "can flag a holding. The dates can differ across holdings. The DCF date is the latest verified "
               "save on the checked 10-K. Each forecast comparison uses the "
               "model available before its own lock. A missing model or incomplete check cannot establish that a "
               "filing is pending. No price history is needed.")
    scope = _scope("board", profile.revision, rows)
    key = st.selectbox("Continue research for", tuple(rows), index=first, format_func=lambda k: k[0], key=scope+"-name")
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
