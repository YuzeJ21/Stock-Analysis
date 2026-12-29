"""Return to the latest capital basis after a verified change to the operating model."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_capital_history as store, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_daily_session import Question
from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_equity_changes import _pinned, _previous
from src.holdings_equity_stress import _input, bridge
from src.holdings_hypothesis_ui import _monitor_revision


@dataclass(frozen=True)
class Update:
    key: tuple
    annual: bool
    evidence: str
    receipt: str

    @property
    def route(self):
        return {"hp-section": "Valuation", "hp-capital-review": self}

    @property
    def title(self):
        what = "a new 10-K" if self.annual else "a DCF change"
        return f"{self.key[0]} · Recheck capital assumptions after {what}"

    def reading(self):
        return Question.build(("capital-review", self.key), self.evidence, self.title,
                              "The last capital assumptions belong to an earlier model. Compare the operating inputs "
                              "and verify the share basis before using the new model for common equity.",
                              "Review the capital basis", holdings=(self.key[0],), **self.route)


def _reviews(profile, root, versions, context, state):
    if not profile.confirmed or profile.unmatched:
        return
    records, revision = store.history(root)
    last = {r.identity: r for r in records}
    for position in profile.positions:
        key = position.identity
        prior, saves = last.get(key), versions.get(key, ())
        if not prior or not saves or key in context["incomplete"] or key not in context["issuers"]:
            continue
        current, _ = verified_dcf(key, saves, context, state, profile.revision)
        if (not current or _utc_timestamp(current.saved) <= _utc_timestamp(prior.saved_at)
                or current.annual.end < prior.period or prior.matches(key, current)):
            continue
        try:
            stress(current, 0, 0)
        except ValueError:
            continue
        before = _pinned(prior, saves)
        after = next((s for s in saves if s["snapshot_sha256"] == current.snapshot_sha256), None)
        earlier = _previous(prior, current, before, after, saves, context, state, profile.revision) if before and after else None
        annual = prior.period != current.annual.end
        if earlier and not annual and earlier.inputs == current.inputs:
            continue
        evidence = _scope(prior, current.filing, current.inputs, current.annual.facts["revenue"], bool(earlier))
        target = Update(key, annual, evidence, _scope(profile.revision, evidence, current.snapshot_sha256))
        yield target, prior, earlier, current, revision


def discover(profile, root, versions, context, state):
    return tuple(item[0] for item in _reviews(profile, root, versions, context, state))


def _models(st, earlier, current):
    def cells(case):
        if not case:
            return ["Unverified"]*8
        terms = case.inputs
        return [case.annual.end, view.money(case.annual.facts["revenue"].value),
                *(view.pct(100*terms[k], signed=False) for k in ("revenue_growth", "fcf_margin", "wacc",
                                                                 "terminal_growth")),
                str(terms["forecast_years"]), view.money(case.model["enterprise_value"])]
    names = ("Annual period end", "Annual sales", "Starting growth", "FCFF margin", "WACC", "Terminal growth",
             "Years", "Modeled enterprise value")
    st.html(view._wrap(view._table("Operating assumptions behind this review", ("Input", "Earlier", "Current"),
                                  list(zip(names, cells(earlier), cells(current), strict=True)))))
    if not earlier:
        st.caption("The previous model or comparable annual evidence could not be verified. Earlier capital inputs "
                   "remain visible as a historical note. No change in per-share value is inferred.")
    elif earlier.filing != current.filing:
        st.link_button(f"Check earlier annual sales · {earlier.annual.end}", earlier.filing["source_url"])


def render(st, target, profile, root, versions, context):
    st.button("Return to Valuation", key="hp-exit-capital-review", on_click=st.session_state.pop,
              args=("hp-capital-review", None))
    try:
        match = next((item for item in _reviews(profile, root, versions, context, st.session_state)
                      if item[0] == target), None)
    except (OSError, ValueError, RecursionError):
        match = None
    if not match:
        st.warning("Capital assumptions, model or evidence changed. Reopen this review from Daily.")
        return
    _, prior, earlier, current, revision = match
    st.text(f"{target.title}\nEarlier model {prior.model_saved} · Current model {current.saved}", width="stretch")
    _models(st, earlier, current)
    st.text(f"Earlier assumptions · {prior.saved_at} · {prior.basis}\n"
            f"Extra assets {view.money(Decimal(prior.assets))} · Claims {view.money(Decimal(prior.claims))} · "
            f"{prior.shares} common shares", width="stretch")
    st.caption("Review the new model’s claims, extra assets outside operating cash flows and whole company shares. "
               "Use the WACC debt basis and account for any splits, other claims and dilution. Enter each amount "
               "explicitly in full USD. No prior figures are applied automatically.")
    capital = _input(st, target.key[0], current, target.receipt)
    if not capital:
        return
    item = bridge(stress(current, 0, 0), capital)
    result = view.money(item.per_share(item.original)) if item.original > 0 else "No positive residual"
    st.text(f"Current model · Common residual {view.money(item.original)} · Per assumed share {result}",
            width="stretch")
    st.caption("Hypothetical only. Saving appends the entered basis on the new model without changing any holding.")
    monitor = _monitor_revision(st)
    if st.button("Save reviewed capital basis on this model", key=_scope(target, capital, monitor, revision)):
        try:
            store.save(root, target.key, capital, current, context, st.session_state, profile.revision, monitor, revision)
        except (OSError, ValueError, RecursionError):
            st.warning("Unable to confirm the save. Check the model, capital history and Monitor before continuing.")
            return
        st.session_state.pop("hp-capital-review", None)
        st.session_state["hp-capital-saved"] = target.key
        st.rerun()
