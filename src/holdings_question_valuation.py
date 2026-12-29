"""Reprice a verified DCF under a sales shock conditional on distinct filed business comparisons."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_attribution import _ALL, _WACC, declines
from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_question_overlap import _clauses, consistent, observed, separate
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices

_GROUPS = ("WACC alone", "Additional from sales", "Depends on missing evidence", "Below threshold", "Model unavailable")


def signal(tests, answers, minimum):
    matched, possible = {}, {}
    known = observed(tests, answers)
    for code, test, row in zip("ABCD", tests, answers):
        if row.status == "Matches":
            matched[code] = possible[code] = _clauses(test)
        elif row.status == "Unknown" and consistent(known, (_clauses(test),)):
            possible[code] = _clauses(test)
    groups = tuple(" + ".join(g) for g in separate(matched, minimum))
    if groups:
        return True, ", ".join(groups)
    if any(separate(possible, minimum)):
        return None, "Incomplete tests"
    return False, "No qualifying group"


@dataclass(frozen=True)
class Effect:
    financing: Decimal
    lower: Decimal
    upper: Decimal
    status: str
    timing: str
    signal: str


def effect(model, tests, answers, minimum, rise, loss, threshold, *, include_known):
    path = declines(model, rise, 0, loss)
    financing, combined = path[_WACC], path[_ALL]
    match, label = signal(tests, answers, minimum)
    filing = model.inventory["latest"].get("quarterly")
    accepted = None
    if (filing and filing["form"] == "10-Q"
            and original_period_filing(model.inventory, filing["period_end"]) == filing):
        accepted = _utc_timestamp(filing["accepted_at"])
    if not accepted:
        timing = "Check filing"
        if match:
            match = None
    elif accepted <= _utc_timestamp(model.saved):
        timing = "Public by save"
        if not include_known:
            match = False
    else:
        timing = "After save"
    low = combined if match is True else financing
    high = financing if match is False else combined
    status = (_GROUPS[0] if financing >= threshold else _GROUPS[1] if low >= threshold
              else _GROUPS[2] if high >= threshold else _GROUPS[3])
    return Effect(financing, low, high, status, timing, label)


def _exposure(st, profile, context, effects, gaps, scope):
    values, day = _prices(profile, context["checks"], context["now"])
    if not values:
        st.caption("Stock weights need current checked closes. Model sensitivity is still available.")
        return
    groups = {label: [] for label in _GROUPS}
    for name in values:
        groups[effects[name].status if name in effects else _GROUPS[-1]].append(name)
    weights = {k: stock_exposure(values, names)[1] for k, names in groups.items()}
    rows = [(label, ", ".join(names) or "—", scenario_weight(weights[label])) for label, names in groups.items()]
    st.html(view._wrap(view._table("Exposure under conditional sales stress", ("EV decline", "Holdings", "Weight"), rows)))
    st.caption(f"At the {day} close. All confirmed stocks stay in the denominator. Each holding appears once. "
               "The additional group crosses the EV threshold only after applying the sales cut. "
               "Weights describe exposure to the scenario, not the size or probability of a stock loss.")
    if gaps:
        from src.holdings_exposure_resolution import render_resolution
        render_resolution(st, values, set(groups[_GROUPS[0]] + groups[_GROUPS[1]]), gaps, _scope(scope, day))


def render_valuation(st, tests, results, companies, profile, history, context, scope):
    if not profile.confirmed or profile.unmatched or {p.identity for p in profile.positions} != set(results):
        return
    models, gaps = {}, {}
    for key in companies:
        model, issue = verified_dcf(key, history.get(key, ()), context, st.session_state, profile.revision)
        if model:
            try:
                stress(model, 0, 0)
            except ValueError as exc:
                issue = str(exc)
        if issue:
            gaps[key[0]] = issue
            st.caption(f"{key[0]} · {issue}")
        else:
            models[key] = model
    if not models:
        return
    token = _scope(scope, tuple((k, m.saved, m.inputs, m.model["projected_fcfs"], m.inventory["latest"])
                                for k, m in models.items()))
    st.caption("Treat the selected patterns as hypothetical warnings only if that matches your reasoning. "
               "A common WACC increase applies to all verified models. Cut the sales level in every projected "
               "year only for qualifying holdings, keeping margins, later growth rates and the discount date fixed. "
               "If a missing result could change qualification, both scenarios are shown.")
    options = {code: _clauses(t) for code, t in zip("ABCD", tests)}
    sizes = [i for i in range(1, len(tests)+1) if any(separate(options, i))]
    minimum = st.selectbox("Matches required for the sales cut, without reused measures", sizes,
                           index=min(1, len(sizes)-1), key=token+"-groups")
    known = st.checkbox("Also apply the sales cut to results public by the model save", key=token+"-known")
    st.caption("The default applies the cut only to later filings. Public availability cannot show whether "
               "you considered a filing. Including earlier results could count the same information twice.")
    a, b, c = st.columns(3)
    rise = a.number_input("WACC increase for every model (bp)", 0, 1500, value=0, key=token+"-wacc")
    loss = b.number_input("Conditional sales cut (%)", 0., 99.99, value=None, key=token+"-sales")
    target = c.number_input("EV decline to investigate (%)", .01, 99.99, value=None, key=token+"-target")
    if loss is None or target is None:
        return
    effects, rows = {}, []
    for key, model in models.items():
        name = key[0]
        try:
            case = effect(model, tests, results[key], minimum, rise, loss, Decimal(str(target)), include_known=known)
        except ValueError as exc:
            gaps[name] = str(exc)
            st.caption(f"{name} · {exc}")
            continue
        effects[name] = case
        if case.status == _GROUPS[2]:
            missing = [f"{code} · {r.issue}" for code, r in zip("ABCD", results[key]) if r.issue]
            gaps[name] = " · ".join(missing) or "Verify the latest 10-Q acceptance."
        def pct(number):
            return view.pct(number, signed=False)
        interval = pct(case.lower) if case.lower == case.upper else f"{pct(case.lower)} to {pct(case.upper)}"
        rows.append((name, case.signal, case.timing, pct(case.financing), interval, case.status))
        with st.expander(f"Check {name} model and filing dates"):
            latest = model.inventory["latest"].get("quarterly")
            st.text(f"DCF saved {model.saved} · WACC {pct(model.inputs['wacc']*100)} · "
                    f"Terminal growth {pct(model.inputs['terminal_growth']*100)} · "
                    f"Saved EV {view.money(model.model['enterprise_value'])}", width="stretch")
            st.link_button(f"{name} · Annual model base", model.annual.source_url, key=token+name+"-annual")
            if latest and case.timing != "Check filing":
                st.link_button(f"{name} · 10-Q accepted {latest['accepted_at']}", latest["source_url"],
                               key=token+name+"-filing")
    cols = ("Holding", "Matching groups", "10-Q timing", "WACC alone", "Combined EV decline", "Threshold")
    st.html(view._wrap(view._table("Valuation sensitivity to followed questions", cols, rows)))
    _exposure(st, profile, context, effects, gaps, _scope(token, minimum, rise, loss, target, known))
