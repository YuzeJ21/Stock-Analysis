"""Isolate sensitivity changes across saved DCFs on the same filing and stock mix."""
from math import isfinite

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_values, stock_exposure
from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_scenarios import scenario_weight
from src.valuation import discount_projected_fcfs


def _cross_drop(path, terms, stressed):
    """Keep WACC and terminal growth together so every cross uses a valid pair."""
    def value(rate, growth):
        discounted, _, terminal = discount_projected_fcfs(path.model["projected_fcfs"],
                                                          wacc=rate, terminal_growth=growth)
        total = sum(discounted) + terminal
        if not isfinite(total) or total <= 0:
            raise ValueError("The crossed cash flow path cannot be valued.")
        return total

    before = value(terms.inputs["wacc"], terms.inputs["terminal_growth"])
    after = value(stressed.wacc, stressed.growth)
    return 100 * (before - after) / before


def attribute(earlier, latest, old, new):
    """Average both orders of changing the saved rate pair and changing the projected path."""
    rates_first = _cross_drop(earlier, latest, new)
    path_first = _cross_drop(latest, earlier, old)
    rates = ((rates_first - old.drop) + (new.drop - path_first)) / 2
    path = ((path_first - old.drop) + (new.drop - rates_first)) / 2
    return rates, path


def _transition(old, new, threshold):
    before, after = old.drop >= threshold, new.drop >= threshold
    if before == after:
        return "Flagged both" if before else "Below both"
    return "Newly flagged" if after else "Cleared"


def _weights(st, basket, changes):
    values = stock_values(basket["positions"])
    rows = []
    for label in ("Newly flagged", "Cleared", "Flagged both", "Below both", "Unmeasured"):
        names = {name for name in values if changes.get(name, "Unmeasured") == label}
        rows.append((label, ", ".join(sorted(names)) or "None", scenario_weight(stock_exposure(values, names)[1])))
    st.html(view._wrap(view._table("Changes in rate sensitivity at current weights",
                                   ("Status", "Holdings", "Stock weight"), rows)))
    st.caption(f"Both sides use all confirmed stock value at the {basket['as_of']} close. Unmeasured includes "
               "any missing side. These are model flags, not portfolio returns.")


def _points(value):
    return view.pct(value if abs(value) >= .005 else 0, unit=" pp")


def render_revisions(st, profile, context, history, cases, results, basket, rise, cut, decline, token, root):
    last = max(_utc_timestamp(cases[name].saved) for name in results)
    cutoffs = sorted({stamp.isoformat() for key in context["issuers"] if key[0] in results
                      for save in history.get(key, ()) if isinstance(save, dict) and isinstance(save.get("context"), dict)
                      and save["context"].get("scenario") and (stamp := _utc_timestamp(save.get("saved_at")))
                      and stamp < last}, reverse=True)
    if not cutoffs:
        st.caption("No earlier scenario save is available for these holdings.")
        return
    st.caption("Use each company’s latest eligible DCF saved by one common time. Both versions must reproduce "
               "against the same current original 10-K. A company with no revision can use the same save twice. "
               "Later conflicting evidence still blocks comparison.")
    stamp = st.selectbox("Include earlier DCFs saved through (UTC)", cutoffs, index=None, key=_scope(token, cutoffs))
    if stamp not in cutoffs:
        return
    rows, changes, details = [], {}, {}
    for key in context["issuers"]:
        name = key[0]
        if name not in results:
            continue
        earlier, reason = verified_dcf(key, history.get(key, ()), context, st.session_state, profile.revision,
                                       saved_through=_utc_timestamp(stamp))
        latest, new = cases[name], results[name]
        if (not earlier or earlier.filing != latest.filing or earlier.annual.start != latest.annual.start
                or getattr(earlier.annual.facts.get("revenue"), "value", None) is None
                or earlier.annual.facts["revenue"].value != getattr(latest.annual.facts.get("revenue"), "value", None)):
            st.caption(f"{name} · Earlier model unavailable. " + (reason or "Annual revenue or filing differs."))
            continue
        try:
            old = stress(earlier, rise, cut)
            rates, path = attribute(earlier, latest, old, new)
        except (ValueError, ArithmeticError) as exc:
            st.caption(f"{name} · Cannot compare the same shock. {exc}")
            continue
        changes[name] = _transition(old, new, decline)
        details[name] = earlier, latest
        rows.append((name, view.pct(old.drop, signed=False), view.pct(new.drop, signed=False),
                     _points(new.drop-old.drop), _points(rates), _points(path), changes[name]))
    if not rows:
        st.caption("No matched models at this cutoff. The current sensitivity check remains available.")
        return
    fields = ("Holding", "Earlier EV decline", "Latest EV decline", "Difference", "Rate assumptions",
              "Cash flow path", "Flag change")
    st.html(view._wrap(view._table("Same shock across saved models", fields, rows)))
    st.caption(f"Apply +{rise} bp WACC and −{cut} bp terminal growth to each model. Positive differences mean "
               "larger declines. Effects in percentage points average both orders of changing the saved rate pair "
               "and the full cash flow path, including forecast length. Display rounding can affect totals.")
    if basket:
        _weights(st, basket, changes)
    name = st.selectbox("Inspect both saved assumptions", list(details), key=_scope(token, stamp, tuple(details)))
    before, after = details[name]
    assumptions = []
    for label, case in (("Earlier", before), ("Latest", after)):
        inputs = case.inputs
        assumptions.append((label, case.saved, f"{inputs['wacc']:.2%}", f"{inputs['terminal_growth']:.2%}",
                            f"{inputs['revenue_growth']:.2%}", f"{inputs['fcf_margin']:.2%}", inputs["forecast_years"]))
    fields = ("Model", "Saved UTC", "WACC", "Terminal growth", "Sales growth input", "FCFF margin", "Years")
    st.html(view._wrap(view._table(f"Assumptions behind the change for {name}", fields, assumptions)))
    st.link_button(f"{name} · Shared 10-K for {before.filing['period_end']}", before.filing["source_url"],
                   key=_scope(token, name, stamp, "shared-annual"))
    if root and before.saved != after.saved:
        from src.holdings_dcf_surprises import render as render_surprises
        key = next(k for k in context["issuers"] if k[0] == name)
        render_surprises(st, root, context, key, history[key], before, after, _scope(token, name, stamp))
