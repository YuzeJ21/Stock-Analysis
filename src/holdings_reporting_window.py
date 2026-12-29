"""Follow a portfolio's locked quarterly estimates through staggered 10-Q acceptances."""
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_draft_benchmark import Comparison, closer, compare
from src.holdings_drivers import reviewed_business_groups
from src.holdings_estimate_benchmark import Score, _company, _detail, _pp
from src.holdings_expectations import Expectation
from src.holdings_filing_impact import Basis
from src.holdings_forecast_offsets import _money
from src.holdings_linked_sales import memberships
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices
from src.holdings_staggered_results import waiting_inventory

TITLE = "Can the remaining 10-Qs change which forecast wins more often?"
DETAIL = "Results and pending sales by holding"
_STATES = ("My estimate", "Model mix", "Tied", "Pending", "Unscored")


@dataclass(frozen=True)
class Window:
    identity: tuple[str, str]
    end: str


@dataclass(frozen=True)
class Reading:
    entry: Expectation
    stamp: datetime
    result: Score | None = None
    pending: Comparison | None = None
    operating: Basis | None = None

    @property
    def status(self):
        return self.result.winner(self.result.original) if self.result else "Pending"


def closed_locks(profile, entries, now):
    keys = {p.identity for p in profile.positions}
    return [e for e in entries if (e.ticker, e.sec_cik) in keys and e.basis in guidance._REVENUE
            and _utc_timestamp(e.saved_at) <= now and e.end < now.date().isoformat()]


def readings(profile, entries, period, context, history, state):
    results = {}
    for position in profile.positions:
        key = position.identity
        matches = [e for e in entries if (e.ticker, e.sec_cik) == key and (e.start, e.end) == period]
        if (len(matches) != 1 or key not in context["issuers"] or key in context["incomplete"]
                or not history.get(key)):
            continue
        entry = matches[0]
        checked = waiting_inventory(Window(key, entry.end), context)
        if checked:
            case = compare(profile, entries, entry, context, state, history[key], at_lock=True)
            if case:
                results[key] = Reading(entry, _utc_timestamp(checked["observed_at"]), pending=case)
        else:
            paths = {}
            scores = tuple(_company(key, [entry], history[key], context, state, profile.revision, operating=paths))
            if len(scores) == 1:
                results[key] = Reading(entry, scores[0].report.accepted_at, result=scores[0],
                                       operating=paths.get(entry.end))
    return results


def classify(members, results):
    available = {k: results[k] for k, stamp in members.items() if k in results
                 and (not stamp or stamp < _utc_timestamp(results[k].entry.saved_at))}
    last = max((r.stamp for r in available.values() if r.result), default=None)
    groups = {state: [] for state in _STATES}
    groups["Fixed ties"] = []
    for key in members:
        item = available.get(key)
        if not item or (item.pending and last and item.stamp <= last):
            groups["Unscored"].append(key[0])
        else:
            groups[item.status].append(key[0])
            if item.pending and Fraction(item.entry.usd) == item.pending.mix:
                groups["Fixed ties"].append(key[0])
    return groups


def limits(groups):
    """Net count of closer estimates. A pending comparison can add at most one in either direction."""
    gap = len(groups["My estimate"]) - len(groups["Model mix"])
    left = len(set(groups["Pending"]) - set(groups["Fixed ties"]))
    if not sum(len(groups[x]) for x in _STATES[:-1]):
        return "No coverage"
    if not left:
        if not gap:
            return "Tied"
        leader = "My estimate" if gap > 0 else "Model mix"
        return leader + (" stays ahead" if groups["Pending"] else "")
    if not gap or abs(gap) < left:
        return "Either can lead"
    leader = "My estimate" if gap > 0 else "Model mix"
    return leader + (" or tie" if abs(gap) == left else " stays ahead")


def _summary(st, sets, results, values):
    def describe(names):
        if not names:
            return "—"
        weight = " · " + scenario_weight(stock_exposure(values, names)[1]) if values else ""
        return ", ".join(sorted(names)) + weight

    rows = []
    for name, members in sets.items():
        groups = classify(members, results)
        rows.append((name, *(describe(groups[k]) for k in _STATES), limits(groups)))
    st.html(view._wrap(view._table(TITLE, ("Scope", *_STATES, "Possible lead"), rows)))
    st.caption("One comparison per holding. Identical forecasts stay pending until filing and can only tie. "
               "Unscored holdings stay outside the possible lead. A pending check must be newer than every "
               "scored filing in its scope. The combined view counts overlapping names once after their latest link.")


def render(st, profile, root, context, history, entries, summaries):
    locks = closed_locks(profile, entries, context["now"])
    windows = sorted({(e.start, e.end) for e in locks}, reverse=True)
    if not windows:
        st.caption("No closed quarters with locked sales estimates for these holdings.")
        return
    period = st.selectbox("Closed fiscal window", windows, format_func=lambda d: " to ".join(d),
                          key="hp-reporting-window")
    results = readings(profile, locks, period, context, history, st.session_state)
    show(st, profile, root, context, locks, summaries, period, results, history)


def show(st, profile, root, context, locks, summaries, period, results, history, *, focus=None):
    keys = tuple(p.identity for p in profile.positions)
    now = context["now"]
    portfolio = dict.fromkeys(keys)
    unknown = classify(portfolio, results)["Unscored"]
    rows = []
    for key in keys:
        name = key[0]
        item = results.get(key)
        if not item:
            matched = any((e.ticker, e.sec_cik) == key and (e.start, e.end) == period for e in locks)
            issue = "Check model and filings" if matched else "No matching lock"
            rows.append((name, issue, "—", "—", "—", "—", "—"))
            continue
        point = Fraction(item.entry.usd)
        model = item.result.original if item.result else item.pending.mix
        actual = _money(item.result.actual) if item.result else "—"
        effect = _pp(item.result.advantage) if item.result else closer(point, model)
        status = "Refresh check" if name in unknown else item.status
        rows.append((name, status, _money(point), _money(model), actual, effect, item.stamp.isoformat()))
    fields = ("Stock", "Closer or status", "My estimate", "Model mix", "Filed", "Error saved or sales to beat model",
              "Accepted or checked UTC")
    st.html(view._wrap(view._table(DETAIL, fields, rows)))
    st.caption("Uses the active annual model year and the last verified DCF before each lock. Positive error saved "
               "means your forecast was closer in year-over-year growth points. Pending means no matching 10-Q "
               "in a fresh post-close check. Other earnings announcements may exist. For years that have rolled "
               "over, use Latest completed 10-K.")
    if not results:
        return
    token = _scope("reporting-window", profile.revision, period, results)
    values, day = _prices(profile, context["checks"], now)
    if values:
        st.caption(f"Stock weights use all confirmed holdings at the {day} close. The lead uses counts.")
    else:
        st.caption("Weights require a common verified close. Counts remain available.")
    groups = reviewed_business_groups(st, root, profile, summaries, set(keys), now, prefix="hp-reporting-links",
                                      inputs=(token, values, day), explanation="Count only estimates locked after "
                                      "the reviewed business link. The holding table covers the full portfolio.")
    if groups is not None:
        sets = memberships(groups) if groups else {"Portfolio": portfolio}
        _summary(st, sets, results, values)
        from src.holdings_guidance_edge import render as guidance_edge
        observations = {k: (r.entry, r.result.original, r.result.actual) if r.result else (r.entry, r.pending.mix, None)
                        for k, r in results.items()}
        guidance_edge(st, root, observations, sets, values, token, reporting=results)
        from src.holdings_sales_exposure import render as exposure
        exposure(st, sets, values, token, reporting=results)
        direct = any(k[0] == focus and row.result for k, row in results.items())
        if any(r.result for r in results.values()) and st.checkbox(
                "Compare reported sales with valuation and price changes", value=direct, key=_scope(token, focus, "impact")):
            from src.holdings_filing_impact import render as impact
            impact(st, profile, root, context, results, sets, values, _scope(token, sets, values, day, focus), history,
                   focus=focus, groups=groups)
    choices = {k[0]: item for k, item in results.items()}
    index = tuple(choices).index(focus) if focus in choices else 0
    name = st.selectbox("Trace a reported or pending forecast", tuple(choices), index=index,
                        key=_scope(token, focus, "choice"))
    item = choices[name]
    if item.result:
        _detail(st, item.result, _scope(token, name))
    else:
        case = item.pending
        if name in unknown:
            st.caption("This check predates the latest portfolio result. It counts only in a narrower scope "
                       "where it follows every scored filing. Refresh in Overview.")
        st.text(f"Model saved {case.saved} · Estimate locked {item.entry.saved_at}\n"
                f"Annual sales target {_money(case.target)} · Filing check {item.stamp.isoformat()}", width="stretch")
        st.link_button("Annual sales base · "+case.filing["period_end"], case.filing["source_url"], key=token+"-base")
        for q in (case.previous, *case.filed):
            st.link_button("10-Q · "+q.period.end, q.period.source_url, key=token+q.period.end)
