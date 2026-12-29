"""Carry the preceding signed growth error to a new verified DCF, one holding at a time."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_business_review import _company
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_progress import _matching_quarters, verified_dcf, year_one
from src.holdings_dcf_rates import stress
from src.holdings_fundamentals import quarter_sources
from src.holdings_hurdle_store import anniversary
from src.holdings_remaining_sales import filed_sales
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices


@dataclass(frozen=True)
class Repeat:
    previous: Decimal
    error_pp: Decimal
    target: Decimal
    revised: Decimal
    original: Decimal
    temporary: Decimal
    persistent: Decimal
    quarters: tuple
    filed: Decimal | None

    def effects(self):
        with localcontext() as ctx:
            ctx.prec = 64
            return tuple(100 * (x-self.original) / self.original for x in (self.temporary, self.persistent))


def _interim(case, key, saves, context):
    """An annual target cannot ignore a more recent checked quarterly total."""
    end = case.annual.end
    checked, now = case.inventory, context["now"]
    if now.date() >= anniversary(_iso_date(end), 1):
        raise ValueError("The model year has ended. Check the next 10-K.")
    if any(g["period_end"] > end for g in checked.get("metadata_gaps", ())):
        raise ValueError("Check incomplete filing dates since the annual close.")
    if not any(q["period_end"] > end for q in checked["periods"]["quarterly"]):
        return None
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    company = _company(context["issuers"][key], source, checked, context["checks"][key],
                       context["coverage"][key], (), (), now)
    year = filed_sales(company, case.annual, now.date())
    if not _matching_quarters(year, checked):
        raise ValueError("Verify all quarters through the current filing before repeating an error.")
    return year


def replay(item, case, interim=None):
    base, target, _ = year_one(case)
    if (item.current != case.filing or base != item.progress.current_usd
            or case.annual.facts["revenue"].definition != item.progress.definition
            or min(base, target, item.progress.prior_usd) <= 0):
        raise ValueError("Need the same annual period, amount and revenue definition in both reviews.")
    stress(case, 0, 0)  # Positive FCFF, reproducible discounting and terminal assumptions.
    with localcontext() as ctx:
        ctx.prec = 64
        prior = item.progress.prior_usd
        cent = Decimal(".01")
        previous = (prior * (1+Decimal(str(item.growth[0])))).quantize(cent, rounding=ROUND_HALF_UP)
        surprise = base - previous
        revised = (target + base * surprise / prior).quantize(cent, rounding=ROUND_HALF_UP)
        if revised <= 0:
            raise ValueError("Repeating the error would imply nonpositive annual sales.")
        if interim and min(target, revised) < interim.filed:
            raise ValueError("Sales already reported exceed the saved or repeated path. Revisit the target.")
        original = Decimal(str(case.model["enterprise_value"]))
        first = Decimal(str(case.model["discounted_fcfs"][0]))
        shift = (revised-target) / target
        return Repeat(previous, 100*surprise/prior, target, revised, original, original + first*shift,
                      original + original*shift, interim.reports if interim else (), interim.filed if interim else None)


def _weights(st, results, profile, context):
    values, day = _prices(profile, context["checks"], context["now"])
    if not values:
        st.caption("Stock weights need checked closes for every confirmed position. The model tests use filings.")
        return
    rows = []
    groups = {"Lower EV": [], "Unchanged": [], "Higher EV": [], "Unmeasured": []}
    for ticker in values:
        row = results.get(ticker)
        direction = "Unmeasured"
        if row:
            direction = ("Lower EV" if row.revised < row.target else "Higher EV" if row.revised > row.target
                         else "Unchanged")
        groups[direction].append(ticker)
    for label, names in groups.items():
        rows.append((label, ", ".join(names) or "—", scenario_weight(stock_exposure(values, names)[1])))
    st.html(view._wrap(view._table("Stock weights if prior sales errors repeat", ("Model effect", "Stock", "Weight"),
                                  rows)))
    st.caption(f"All confirmed stocks at the {day} close. Each business repeats its own signed error. "
               "The weights describe exposure to this scenario. They do not predict a stock return or establish "
               "a common cause.")
    if any(r.revised < r.target for r in results.values()):
        limit = st.number_input("Flag model EV declines of at least (%)", min_value=0.01, max_value=100.,
                                value=None, key="hp-repeat-threshold")
        if limit is not None:
            lines = []
            for label, index in (("One year only", 0), ("Lasting", 1)):
                flagged = {name for name, r in results.items() if r.effects()[index] <= -Decimal(str(limit))}
                possible = flagged | (values.keys() - results.keys())
                lines.append((label, ", ".join(sorted(flagged)) or "—", scenario_weight(stock_exposure(values, flagged)[1]),
                              scenario_weight(stock_exposure(values, possible)[1])))
            st.html(view._wrap(view._table("Exposure if the miss lasts", ("Sales change", "Flagged", "Known weight",
                                           "Including all unmeasured"), lines)))
            return values, day, limit


def render(st, profile, history, outcomes, context, *, root=None, summaries=None):
    if set(context["issuers"]) != {p.identity for p in profile.positions}:
        st.caption("Confirm this set of holdings before replaying prior errors.")
        return
    cases, results, rows, interim_years = {}, {}, [], {}
    for key in context["issuers"]:
        name = key[0]
        item = outcomes.get(name)
        if not item:
            continue
        saves = history.get(key, ())
        case, reason = verified_dcf(key, saves, context, st.session_state, profile.revision)
        if not case:
            st.caption(f"{name} · {reason}")
            continue
        try:
            interim = _interim(case, key, saves, context)
            result = replay(item, case, interim)
        except ValueError as exc:
            st.caption(f"{name} · {exc}")
            continue
        results[name], cases[name] = result, case
        if interim:
            interim_years[key] = interim
        rows.append((name, item.current["period_end"], view.pct(result.error_pp, unit=" pp"),
                     view.money(result.target), view.money(result.revised), *(view.pct(x) for x in result.effects())))
    if not rows:
        st.caption("Need a pre-close model and a verified positive cash flow model on the following annual filing.")
        return
    cols = ("Holding", "Last fiscal end", "Growth surprise", "New target", "Repeat sales", "EV · one year", "EV · lasting")
    st.html(view._wrap(view._table("Repeat each holding’s last sales error", cols, rows)))
    st.caption("Add last year’s actual growth minus modeled growth in percentage points to this year’s target growth. "
               "Targets are rounded to cents. One year changes only the first discounted cash flow. Lasting keeps "
               "the sales level shift through all forecast years and terminal value. Both hold margins and discount "
               "assumptions fixed. One observation is a stress test, not evidence of a recurring bias.")
    exposure = _weights(st, results, profile, context)
    matches = None
    if exposure and root and summaries and st.checkbox(
            "Which shared assumptions amplify the risk to common equity?", key="hp-repeat-common"):
        from src.holdings_repeat_evidence import matched_sales
        from src.holdings_repeat_links import render as links
        matches = matched_sales(context, history, interim_years, cases)
        links(st, profile, root, summaries, context["now"], cases, results, outcomes, *exposure, matches=matches)
    name = st.selectbox("Trace the repeated sales error", list(results), key="hp-repeat-trace")
    if name not in results:
        return
    if interim_years and st.checkbox("Which sales path do the new filings support?", key="hp-repeat-filings"):
        from src.holdings_repeat_evidence import render as inspect
        inspect(st, profile, root, context, history, interim_years, cases, results, outcomes, name, matches=matches)
    if (root and any(results[key[0]].revised < results[key[0]].target for key in interim_years)
            and st.checkbox("Could a repeat slip through my next earnings review?", key="hp-repeat-next")):
        from src.holdings_repeat_evidence import matched_sales
        from src.holdings_repeat_next import render as prepare
        if matches is None:
            matches = matched_sales(context, history, interim_years, cases)
        prepare(st, root, profile, context, history, matches, cases, results)
    row, case, item = results[name], cases[name], outcomes[name]
    st.text(f"{name} · Model saved {item.saved} · Base {view.exact_usd(item.progress.prior_usd)} · "
            f"Expected {view.exact_usd(row.previous)} · Reported {view.exact_usd(item.progress.current_usd)}\n"
            f"New model saved {case.saved} · EV {view.money(row.original)} · One year {view.money(row.temporary)} · "
            f"Lasting {view.money(row.persistent)}", width="stretch")
    if row.filed is not None:
        st.text(f"Reported through {row.quarters[-1].period.end} · {view.exact_usd(row.filed)} · "
                f"Still needed under saved target {view.exact_usd(row.target-row.filed)} · "
                f"Under repeat {view.exact_usd(row.revised-row.filed)}", width="stretch")
    else:
        st.caption("No later direct 10-Q in the checked inventory. Both amounts are full-year scenarios.")
    with st.expander("Check the filings used in this replay"):
        for filing in (item.old, item.current):
            st.link_button(f"{name} · 10-K · {filing['period_end']}", filing["source_url"],
                           key="hp-repeat-"+filing["accession"])
        for quarter in row.quarters:
            st.link_button(f"{name} · 10-Q · {quarter.period.end}", quarter.period.source_url,
                           key="hp-repeat-"+quarter.period.accession)
