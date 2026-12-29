"""One reading question per inconsistent group of still-open investment assumptions."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_expectations as estimates, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_explanation_ranges import _label
from src.holdings_forecast_feasibility import _figure, _text, intervals, matching_entries
from src.holdings_joint_explanations import _explain, choices, connected, solve


@dataclass(frozen=True)
class Conflict:
    ref: str
    end: str
    identities: tuple
    evidence: tuple
    independent: bool

    @property
    def names(self):
        return ", ".join(k[0] for k in self.identities)

    @property
    def reason(self):
        if self.independent:
            return "No combination of the predicted ranges fits, even before applying locked amounts."
        return "The ranges can fit together until your locked estimates are included."

    def route(self, sheet):
        return {"hp-section": "Business review", "hp-portfolio-focus": (sheet, self.ref, None, self)}


def _analyze(levels, known):
    first = next(iter(levels))
    fixed = matching_entries(levels, known)
    if len(levels) < 2 and len(fixed) < 2:
        return
    options = choices(levels)
    alone = solve(options, {})
    answer = alone if alone.conflicts or not fixed else solve(options, {k: Decimal(r.usd) for k, r in fixed.items()})
    if not answer.conflicts:
        return
    identities = tuple(sorted({level[0] for definitions in levels.values() for level in definitions}))
    evidence = tuple(levels), tuple(journal.reference(r) for r in fixed.values())
    cue = Conflict(first, next(iter(levels[first]))[2], identities, evidence, bool(alone.conflicts))
    return cue, answer, fixed


def _known(entries, now):
    return {_figure(r): r for r in entries if _utc_timestamp(r.saved_at) <= now and r.end > str(now.date())}


def conflicts(plans, entries, now):
    active = {ref: p for ref, p in plans.items() if isinstance(p, journal.RangeInvestigation)
              and p.links[0].end > str(now.date()) and _utc_timestamp(p.saved_at) <= now}
    known = _known(entries, now)
    seen = set()
    for ref, plan in active.items():
        if ref in seen:
            continue
        levels = connected(plan, active)
        seen.update(levels)
        result = _analyze(levels, known)
        if result:
            yield result[0]


def render(st, root, profile, plan, plans, now, focus, prefix):
    key = prefix+"-conflict"
    if focus:
        st.session_state[key] = focus
    expected = st.session_state.get(key)
    if not expected:
        return
    try:
        entries, _ = estimates.expectations(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Verify the private forecasts before checking this conflict.")
        return
    levels = connected(plan, plans)
    result = _analyze(levels, _known(entries, now)) if plan.links[0].end > str(now.date()) else None
    if not result or result[0] != expected:
        st.session_state.pop(key, None)
        st.warning("This forecast conflict changed. Return to Daily research for the current comparison.")
        return
    cue, answer, fixed = result
    st.markdown("**Conflicting assumptions before quarter end**")
    st.text(f"{cue.names} · Quarter ending {cue.end} · {cue.reason}", width="stretch")
    labels = {k: f"{link.ticker} · {_label(link, pair.basis)}"
              for definitions in levels.values() for k, (link, pair) in definitions.items()}
    rows = [(n, plans[ref].saved_at, plans[ref].event, plans[ref].question) for n, ref in enumerate(levels, 1)]
    st.html(view._wrap(view._table("Investigations behind this conflict",
                                  ("No.", "Saved", "Original", "Alternative"), rows)))
    options = choices(levels)
    amounts = {k: Decimal(r.usd) for k, r in fixed.items()}
    _explain(st, answer, options, amounts, labels, source="Locked")
    if fixed and not cue.independent:
        rows = []
        for level, row in fixed.items():
            others = {k: value for k, value in amounts.items() if k != level}
            bands = intervals(options, level, others)
            rows.append((labels[level], row.saved_at, view.exact_usd(amounts[level]), _text(bands)))
        fields = ("Figure", "Locked", "My point", "Compatible USD if only this point were free")
        st.html(view._wrap(view._table("Can one assumption explain the conflict?", fields, rows)))
        st.caption("Each row holds every other point fixed. None means that relaxing this amount alone cannot "
                   "reconcile the predictions. These are hypothetical ranges. Your locked estimates stay unchanged.")
        for level, row in fixed.items():
            st.button(f"Review locked {row.ticker} estimates for {row.end}", key=_scope(key, level),
                      on_click=st.session_state.update, args=({"hp-section": "Financials",
                                                              "hp-expectation-focus": (*level[0], row.end)},))
    st.caption("Review the original reasoning and decide which assumption needs further evidence. "
               "Reading this question leaves all forecasts and judgments unchanged.")
    if len(levels) > 1:
        ref = st.selectbox("Inspect another test in this conflict", list(levels), index=None, key=_scope(key, cue),
                           format_func=lambda r: f"{plans[r].event} · {plans[r].saved_at}")
        if ref:
            st.button("Review that test", key=key+"-inspect", on_click=st.session_state.update,
                      args=({"hp-portfolio-focus": (profile.revision, ref, None)},))
