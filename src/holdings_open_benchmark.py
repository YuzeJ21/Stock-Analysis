"""Compare one open fiscal window across current holdings using only pre-lock models."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_draft_benchmark import Comparison, closer, compare
from src.holdings_drivers import reviewed_business_groups
from src.holdings_expectations import Expectation
from src.holdings_forecast_offsets import _money
from src.holdings_linked_sales import memberships
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices

TITLE = "Which open estimates depend on the same direction?"
DETAIL = "What would beat the model at lock?"


@dataclass(frozen=True)
class Call:
    entry: Expectation
    case: Comparison

    @property
    def direction(self):
        gap = Fraction(self.entry.usd) - self.case.mix
        return "Above" if gap > 0 else "Below" if gap < 0 else "Equal"

    @property
    def trigger(self):
        if not self.entry.review_when:
            return "No rule"
        limit = Fraction(self.entry.review_usd)
        hit = self.case.mix < limit if self.entry.review_when == "Below" else self.case.mix > limit
        return "Review" if hit else "Quiet"

    def repeated(self, after=None):
        prior = self.case.prior
        if not prior or (after and _utc_timestamp(prior.entry.saved_at) <= after):
            return "Unknown"
        if (Fraction(prior.entry.usd) - prior.original) * (Fraction(self.entry.usd) - self.case.mix) <= 0:
            return "No"
        return "After larger error" if prior.gain(prior.original) < 0 else "After tie or gain"


def _exposure(st, sets, calls, values):
    def describe(keys):
        names = sorted(key[0] for key in keys)
        if not names:
            return "—"
        weight = " · " + scenario_weight(stock_exposure(values, names)[1]) if values else ""
        return ", ".join(names) + weight

    rows = []
    for name, members in sets.items():
        eligible = {k: calls[k] for k, stamp in members.items() if k in calls
                    and (not stamp or stamp < _utc_timestamp(calls[k].entry.saved_at))}
        for side in ("Above", "Below"):
            same = {k: call for k, call in eligible.items() if call.direction == side}
            repeated = [k for k, call in same.items() if call.repeated(members[k]) == "After larger error"]
            quiet = [k for k, call in same.items() if call.trigger != "Review"]
            unknown = [k for k, call in same.items() if call.repeated(members[k]) == "Unknown"]
            rows.append((name, side, describe(same), describe(quiet), describe(repeated), describe(unknown),
                         describe(members.keys() - eligible.keys())))
    fields = ("Scope", "Estimate vs mix", "Holdings", "No trigger at mix", "Repeated after larger error",
              "Prior unknown", "No eligible lock in scope")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("A repeat means taking the same side of the model as a year ago after the earlier estimate "
               "missed by more than its model. Both locks must follow a selected link to count as a repeat. "
               "The combined row uses the latest applicable link date for each holding. "
               "Equal estimates are outside both directions.")


def _trace(st, calls, token, focus):
    choices = sorted(k[0] for k in calls)
    index = choices.index(focus.name) if focus else 0
    name = st.selectbox("Inspect an open estimate", choices, index=index, key=token+"-trace")
    call = next(v for k, v in calls.items() if k[0] == name)
    entry, case = call.entry, call.case
    st.text(f"{name} · Model saved {case.saved} · Forecast locked {entry.saved_at}\n"
            f"Annual model sales {_money(case.target)} · Year-ago quarter {_money(case.previous.figures[entry.basis])}",
            width="stretch")
    if entry.reason:
        st.text("My reasoning · "+entry.reason, width="stretch")
    if entry.alternative:
        st.text("Alternative · "+entry.alternative, width="stretch")
    if entry.review_when:
        st.caption(f"Review {entry.review_when.lower()} {_money(entry.review_usd)}. Equality stays quiet.")
    from src.holdings_profit_hurdle import preview as profit_hurdle
    profit_hurdle(st, entry, case, _scope(token, name), locked=True)
    if case.prior:
        row = case.prior
        st.text(f"Year-ago model {row.saved} · Estimate locked {row.entry.saved_at}\n"
                f"Estimate {_money(row.entry.usd)} · Model mix {_money(row.original)} · Filed {_money(row.actual)}",
                width="stretch")
        if row.entry.reason:
            st.text("Year-ago reasoning · "+row.entry.reason, width="stretch")
    if case.learning:
        from src.holdings_revision_rehearsal import render as rehearsal
        rehearsal(st, entry, case, _scope(token, name))
    filings = [case.filing] + ([case.prior.filing] if case.prior else [])
    reports = [case.previous, *case.filed] + ([case.prior.prior] if case.prior else [])
    with st.expander("Verify the sales model inputs"):
        for f in filings:
            st.link_button("Annual · "+f["period_end"], f["source_url"], key=token+f["period_end"])
        for q in reports:
            st.link_button("Quarter · "+q.period.end, q.period.source_url, key=token+q.period.end)


def render(st, profile, root, context, history, entries, summaries, *, focus=None):
    now = context["now"]
    keys = tuple(p.identity for p in profile.positions)
    pending = [e for e in entries if (e.ticker, e.sec_cik) in keys and e.basis in guidance._REVENUE
               and _utc_timestamp(e.saved_at) <= now and e.end > now.date().isoformat()]
    windows = sorted({(e.start, e.end) for e in pending})
    if focus and (not profile.confirmed or profile.unmatched or focus.period not in windows):
        st.warning("This open forecast changed. Check the current portfolio in Overview.")
        return
    if not windows:
        st.caption("No locked sales estimates for an open quarter. Start one in Financials.")
        return
    period = focus.period if focus else st.selectbox(
        "Open fiscal window", windows, format_func=lambda dates: " to ".join(dates), key="hp-open-sales-window")
    rows, calls = [], {}
    for key in keys:
        matches = [e for e in pending if (e.ticker, e.sec_cik) == key and (e.start, e.end) == period]
        case = (compare(profile, entries, matches[0], context, st.session_state, history.get(key), at_lock=True)
                if len(matches) == 1 else None)
        if not case:
            issue = "Check model and filings" if matches else "No matching lock"
            rows.append((key[0], issue, "—", "—", "—", "—", "—"))
            continue
        call = calls[key] = Call(matches[0], case)
        point = Fraction(call.entry.usd)
        rows.append((key[0], call.direction, _money(point), _money(case.mix), closer(point, case.mix),
                     call.trigger, call.repeated()))
    if focus:
        if not any(key[0] == focus.name and _scope(profile.revision, key, c.entry, c.case) == focus.receipt
                   for key, c in calls.items()):
            st.warning("This open forecast changed. Check the current portfolio in Overview.")
            return
        st.subheader(f"{focus.name} · Open forecast ending {period[1]}")
    fields = ("Holding", "Vs model", "My estimate", "Model mix", "Sales to beat model", "Rule at mix", "Same side YoY")
    st.html(view._wrap(view._table(DETAIL, fields, rows)))
    st.caption("Only the next direct quarter qualifies. Check for a verified DCF saved before lock and "
               "matching 10-Qs available by then. The model allocates annual sales using last year’s share. "
               "The test uses unrounded amounts and excludes ties. A quiet rule or missing rule gives no trigger.")
    if not calls:
        return
    token = _scope("open-sales", profile.revision, calls, focus)
    values, day = _prices(profile, context["checks"], now)
    if values:
        st.caption(f"Weights use all confirmed stocks at the {day} close. They measure current exposure, "
                   "not the likelihood or size of a loss.")
    else:
        st.caption("Current weights need checked closes for every holding. The sales comparisons remain available.")
    groups = reviewed_business_groups(st, root, profile, summaries, set(keys), now, prefix="hp-open-sales",
                                      inputs=(token, values, day), explanation="The holding table covers all stocks. "
                                      "Linked comparisons count only forecasts locked after the link was saved.")
    if groups is not None:
        sets = memberships(groups) if groups else {"Portfolio": dict.fromkeys(keys)}
        _exposure(st, sets, calls, values)
        from src.holdings_guidance_edge import render as guidance_edge
        guidance_edge(st, root, {k: (c.entry, c.case.mix, None) for k, c in calls.items()}, sets, values, token)
        from src.holdings_sales_exposure import render as exposure
        exposure(st, sets, values, token, calls=calls)
        if groups:
            from src.holdings_open_growth import render as check_growth
            check_growth(st, groups, calls, history, context, token)
    _trace(st, calls, token, focus)
