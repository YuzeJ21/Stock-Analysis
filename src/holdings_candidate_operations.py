"""Compare an unheld business with the stock basket under common changes to operating inputs."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import isclose

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_candidate_rates import bands, _format
from src.holdings_dcf_progress import VerifiedDCF, verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_estimate_benchmark import _amount
from src.holdings_filing_impact import _percent
from src.holdings_research_priority import eligible
from src.holdings_scenarios import scenario_rate
from src.holdings_shared_theses import _prices
from src.online_research_tools import run_online_scenario
from src.valuation import DEFAULT_MAX_FCF_MARGIN, discount_projected_fcfs

OPEN = "Would this business be less sensitive to slower sales and lower cash margins?"
TITLE = "Operating stress across the candidate and my holdings"
COMPARE = "What cash margin would match each holding’s resilience?"
WEIGHT = "Stock weight exposed to the operating stress"
FIXED = "Cut each applied forecast year"
ENTERED = "Cut the entered rate and recalculate"


def _value(model, rates, margin):
    flow = model.model["assumptions"]["source_revenue"] * margin
    flows = []
    for rate in rates:
        flow *= 1 + rate
        flows.append(flow)
    explicit, _, terminal = discount_projected_fcfs(flows, wacc=model.inputs["wacc"],
                                                    terminal_growth=model.inputs["terminal_growth"])
    return Fraction(str(sum(explicit) + terminal))


@dataclass(frozen=True)
class Operating:
    case: VerifiedDCF
    inputs: dict
    path: tuple
    recalculated: tuple
    initial: Fraction
    growth_only: Fraction
    margin_only: Fraction
    final: Fraction

    @property
    def change(self):
        return self.final / self.initial - 1

    def matching_margin(self, other):
        """Solve the candidate margin at the reference EV ratio, without transferring its absolute EV."""
        target = self.initial * other.final / other.initial
        required = target * Fraction(str(self.case.inputs["fcf_margin"])) / self.growth_only
        if required > Fraction(str(DEFAULT_MAX_FCF_MARGIN)):
            return None, "Above model limit"
        if isclose(_value(self.case, self.path, float(required)), target, rel_tol=1e-10):
            return required, ""
        return None, "Unverified"


def simulate(key, saves, context, state, revision, growth, margin, *, mode=FIXED):
    if not all(type(x) is int and x >= 0 for x in (growth, margin)):
        raise ValueError("Use nonnegative whole basis point changes.")
    model, _ = verified_dcf(key, saves, context, state, revision)
    if not model:
        raise ValueError("Check the original 10-K and saved DCF.")
    stamps = [s for s in saves if s["context"].get("scenario") is not None]
    if not stamps or any(not _utc_timestamp(s["saved_at"]) for s in stamps):
        raise ValueError("Check the saved model dates.")
    latest = max(_utc_timestamp(s["saved_at"]) for s in stamps)
    versions = [s for s in stamps if _utc_timestamp(s["saved_at"]) == latest]
    if (len(versions) != 1 or versions[0]["snapshot_sha256"] != model.snapshot_sha256
            or versions[0]["snapshot_id"] != model.snapshot_id or _utc_timestamp(model.saved) != latest):
        raise ValueError("The latest saved model could not be reproduced unambiguously.")
    stress(model, 0, 0)
    save, old = versions[0], model.inputs
    lower = Decimal(str(old["revenue_growth"])) - Decimal(growth) / 10000
    cash = Decimal(str(old["fcf_margin"])) - Decimal(margin) / 10000
    if cash <= 0 or mode not in (FIXED, ENTERED) or (mode == ENTERED and lower < Decimal("-.50")):
        raise ValueError("Outside positive cash margins or the supported growth range.")
    combined = old | {"fcf_margin": float(cash)}
    original = tuple(model.model["assumptions"]["growth_path"])
    revised = run_online_scenario(save["context"], combined | {"revenue_growth": float(lower)})
    recalculated = tuple(revised["assumptions"]["growth_path"]) if revised["status"] == "calculated" else ()
    if mode == FIXED:
        path = tuple(float(Decimal(str(r)) - Decimal(growth)/10000) for r in original)
    else:
        path = recalculated
        combined["revenue_growth"] = float(lower)
    if not path or min(path) < -.5:
        raise ValueError("Outside the supported growth range.")
    initial = Fraction(str(model.model["enterprise_value"]))
    growth_only = _value(model, path, old["fcf_margin"])
    final = _value(model, path, float(cash))
    # At fixed growth the kernel is linear in margin. Verify both endpoints before using
    # the exact ratio, so a 20% to 18% margin change still meets an inclusive 10% test.
    ratio = Fraction(cash) / Fraction(str(old["fcf_margin"]))
    if (_value(model, original, old["fcf_margin"]) != initial
            or mode == ENTERED and not isclose(final, revised["enterprise_value"], rel_tol=1e-10)
            or not isclose(final, growth_only*ratio, rel_tol=1e-10)
            or not isclose(_value(model, original, float(cash)), initial*ratio, rel_tol=1e-10)):
        raise ValueError("Check the applied growth and margin assumptions.")
    return Operating(model, combined, path, recalculated, initial, growth_only, initial*ratio, growth_only*ratio)


def _rate(value):
    return view.pct(Decimal(str(value))*100, signed=False)


def _weight_review(st, profile, checks, now, candidate, results, token):
    values, day = _prices(profile, checks, now)
    if not values:
        st.caption("A common verified stock close is needed for portfolio weights. Model comparisons remain available.")
        return
    scope = _scope(token, day, values)
    loss = st.number_input("Flag modeled EV declines of at least (%)", min_value=.01, max_value=100.,
                           value=None, key=scope+"-loss")
    size = st.number_input(f"Hypothetical {candidate} weight for the operating test (%)", value=None,
                           min_value=.01, max_value=100., key=scope+"-size")
    if loss is None or size is None:
        return
    flags = {name: 0 if -row.change*100 >= Fraction(str(loss)) else None for name, row in results.items()}
    rows = []
    for ticker in values:
        try:
            band, = bands(values, flags, candidate, ticker, Fraction(str(size)), 0)
        except ValueError:
            rows.append((ticker, "Weight too small", "—", "—"))
        else:
            rows.append((ticker, _format(band.before), _format(band.after), _format(band.change, change=True)))
    st.html(view._wrap(view._table(WEIGHT, ("Reference", "Now", "With candidate", "Change · pp"), rows)))
    hits = ", ".join(name for name, flag in flags.items() if flag == 0)
    unknown = ", ".join(name for name in values if name not in flags)
    st.caption(f"{day} close · Flagged models including candidate where applicable · {hits or 'None'}. "
               f"Unmeasured holdings · {unknown or 'None'}. Each row exchanges the same hypothetical weight with "
               "one holding. Ranges allow unknown holdings to fall on either side, consistently before and after. "
               "Weights describe exposure to a model decline. They cannot estimate portfolio returns.")


def render(st, profile, watchlist, key, records, checks, now, token):
    held = [p.identity for p in profile.positions if eligible((key, p.identity), profile, watchlist)]
    if key not in records or not held or not st.checkbox(OPEN, key=token+"-operating"):
        return
    selected = {k: records[k] for k in (key, *held) if k in records}
    context = dict(issuers={k: watchlist[k][0] for k in selected}, now=now, checks=checks, incomplete=set(),
                   coverage={k: r.coverage for k, r in selected.items()},
                   inventories={k: r.inventory for k, r in selected.items()})
    scope = _scope(token, "operations", key, profile.revision)
    mode = st.radio("How to lower growth", (FIXED, ENTERED), key=scope+"-how")
    growth = st.number_input("Cut to revenue growth (bp)", min_value=0, max_value=9000, value=None,
                             key=scope+"-growth")
    margin = st.number_input("Cut to FCFF margin (bp)", min_value=0, max_value=4500, value=None, key=scope+"-margin")
    if growth is None or margin is None or growth + margin == 0:
        st.caption("Enter both changes, using zero for an unchanged input. 100 basis points equal one percentage point.")
        return
    results, holds = {}, []
    for identity, record in selected.items():
        try:
            results[identity[0]] = simulate(identity, record.saves, context, st.session_state, profile.revision,
                                            growth, margin, mode=mode)
        except ValueError as exc:
            holds.append((identity[0], str(exc)))
        except (TypeError, KeyError, IndexError, ArithmeticError, RecursionError, AttributeError):
            holds.append((identity[0], "Check the model inputs."))
    holds.extend((p.ticker, "No comparable saved research.") for p in profile.positions if p.identity not in selected)
    if holds:
        st.html(view._wrap(view._table("Unmeasured operating exposure", ("Company", "Reason"), holds)))
    candidate = key[0]
    if candidate not in results:
        st.caption("Check the candidate’s model before comparing operating sensitivity.")
        return
    rows, comparisons = [], []
    chosen = results[candidate]
    for name, row in results.items():
        start = row.case.inputs
        rows.append((name, _rate(start["revenue_growth"])+" → "+_rate(row.inputs["revenue_growth"]),
                     _rate(row.case.model["assumptions"]["growth_path"][0])+" → "+_rate(row.path[0]),
                     _rate(start["fcf_margin"])+" → "+_rate(row.inputs["fcf_margin"]),
                     _percent(row.growth_only/row.initial-1), _percent(row.margin_only/row.initial-1),
                     _percent(row.change)))
        if name != candidate:
            required, issue = chosen.matching_margin(row)
            gap = chosen.change - row.change
            comparisons.append((name, scenario_rate(_amount(100*gap), " pp"), issue or view.pct(
                _amount(100*required), signed=False), "—" if issue else scenario_rate(
                    _amount(100*(Fraction(str(chosen.inputs["fcf_margin"]))-required)), " pp")))
    fields = ("Name", "Entered growth", "Year-one growth", "FCFF margin", "Growth only", "Margin only", "Combined EV")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption(("The cut applies to every forecast year after normalization. The original entered rate stays fixed. "
                if mode == FIXED else "Each model recalculates the applied growth path from the lower entered rate. ")
               + "The last three columns are separate changes from the same enterprise value. Do not add them.")
    higher = [name for name, row in results.items() if row.recalculated and
              _value(row.case, row.recalculated, row.case.inputs["fcf_margin"]) > row.initial]
    if higher:
        st.caption("Lowering the entered rate raises growth-only EV for " + ", ".join(higher) +
                   ". Normalization can raise later growth rates. Trace the annual paths below.")
    if comparisons:
        st.html(view._wrap(view._table(COMPARE, ("Holding", "Candidate EV change minus holding",
                                                "Required margin", "Stressed margin minus required"), comparisons)))
        st.caption(f"At {candidate}’s stressed growth, solve for the FCFF margin that matches each holding’s "
                   "percentage change in EV. A positive margin gap means the candidate has room to absorb a further cut.")
    detail = _scope(scope, mode, growth, margin, [(name, r.case.snapshot_sha256) for name, r in results.items()])
    with st.expander("Trace saved operating models"):
        for name, row in results.items():
            filing = row.case.filing
            st.text(f"{name} · Saved {row.case.saved} · {row.case.inputs['forecast_years']} years · "
                    f"WACC {_rate(row.case.inputs['wacc'])} · Terminal growth {_rate(row.case.inputs['terminal_growth'])}",
                    width="stretch")
            st.link_button(name+" · 10-K · "+filing["period_end"], filing["source_url"], key=detail+"-"+name)
            for label, path in (("Saved", row.case.model["assumptions"]["growth_path"]),
                                ("Tested", row.path), ("Recalculated from entry", row.recalculated)):
                if path:
                    st.text(label+" · "+" → ".join(map(_rate, path)), width="stretch")
    _weight_review(st, profile, checks, now, candidate, results, detail)
