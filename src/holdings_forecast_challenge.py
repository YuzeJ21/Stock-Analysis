"""Test a draft against earlier quarters where only the alternative direction held."""
from dataclasses import dataclass
from decimal import localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_explanation_search import dollar_direction


@dataclass(frozen=True)
class Challenge:
    entry: object
    window: str
    prediction: tuple
    baseline: tuple
    outcome: tuple

    @property
    def key(self):
        return _scope("alternative", self)

    @property
    def label(self):
        return (f"{self.entry.basis} · {self.baseline[0]} to {self.entry.end} · "
                f"{self.window} · {self.prediction[1]}")


def _comparison(receipt, entry):
    if len(receipt) != 7 or receipt[0] != (entry.ticker, entry.sec_cik):
        return None
    _, _, end, _, url, accepted, rows = receipt
    if accepted >= _utc_timestamp(entry.saved_at):
        return None
    for basis, value, pair in rows:
        if basis == entry.basis and value is not None and pair and all(pair) and pair[0] != pair[1]:
            return (end, value, url, accepted), pair


def alternatives(history, directions):
    """Reuse the same checked reports, timing and quarter lengths as the recent forecast review."""
    found = []
    for entry, report in history:
        if not report.matches(entry) or report.conflict_message([entry]):
            continue
        for window in ("YoY", "QoQ"):
            match = _comparison(directions.get((entry.end, window), ()), entry)
            if not match:
                continue
            base, pair = match
            outcome = (entry.end, report.figures[entry.basis], report.period.source_url, report.accepted_at)
            if dollar_direction(base[1], outcome[1]) == pair[1]:
                found.append(Challenge(entry, window, pair, base, outcome))
    return {case.key: case for case in found}


def ask_on_preview(st, cases, scope):
    if not cases:
        return (), False
    with st.expander("Challenge this draft with past alternatives"):
        st.caption("Preview tests each matching case manually. To also ask Apple’s on-device model, select "
                   "up to four results. Only your two draft explanations and the selected matching directions, "
                   "measure and dates go to the model. No cloud fallback. No earlier notes or amounts are added.")
        picked = st.multiselect("Earlier results for this Mac", list(cases), max_selections=4,
                                format_func=lambda k: cases[k].label, key=_scope(scope, tuple(cases)))
        ask = st.form_submit_button("Preview and ask this Mac")
    return picked, ask


def _question(st, draft, chosen):
    from src import holdings_passage_review as local

    if not chosen:
        st.caption("Select a matching earlier result to ask this Mac. The manual comparison remains available.")
        return
    options = dict(zip("ABCD", chosen))
    excerpts = {k: (c.outcome[3].date(), c.label, "") for k, c in options.items()}
    result = local.select_passage(draft.reason, draft.alternative, excerpts)
    if not isinstance(result, tuple):
        st.caption(local._HOLDS.get(result, local._HOLDS["unavailable"]))
        return
    code, angle = result
    if code in options and angle in local._TESTS:
        st.text("Suggested question · " + options[code].label + "\n" + "\n".join(local._TESTS[angle]),
                width="stretch")


def _replay(st, case, draft, base, *, income):
    old = case.entry
    st.text(f"{old.ticker} · {case.label} · Locked {old.saved_at}\n"
            f"Earlier assumption · {old.reason}\nEarlier alternative · {old.alternative}", width="stretch")
    a, b = case.baseline[1], case.outcome[1]
    with localcontext() as ctx:
        ctx.prec = 80
        change = b - a
        trial = base[1] + change
        st.text(f"Reported · {view.exact_usd(a)} to {view.exact_usd(b)} · {view.exact_usd(change, signed=True)}")
        if not income and trial < 0:
            st.caption("The same dollar change would imply negative revenue. No range or threshold test shown.")
        else:
            result = draft.test_result(trial)
            check = {None: "No review rule", True: "Review triggered", False: "No review triggered"}[result]
            st.text(f"Hypothetical · {view.exact_usd(base[1])} {view.exact_usd(change, signed=True)} "
                    f"= {view.exact_usd(trial)} · {draft.range_result(trial) or 'No range'} · {check}",
                    width="stretch")
            if result is False:
                st.caption("This would contradict your stated direction without triggering review. "
                           "Which other measure would tell you to reconsider?")
            elif result is None:
                st.caption("Would this result warrant a review? You can set a threshold above.")
    for label, source in zip(("Earlier baseline", "Earlier result", "Draft baseline"),
                             (case.baseline, case.outcome, base), strict=True):
        end, _, url, accepted = source
        st.link_button(f"{label} · 10-Q ended {end} · Accepted {accepted.date()}", url,
                       key=_scope(case.key, label, source))


def render_challenge(st, cases, draft, prior, previous, picked, ask, *, income):
    if not cases:
        return
    matches = {}
    for k, case in cases.items():
        current = _comparison(prior if case.window == "YoY" else previous, draft)
        if current and current[1] == case.prediction:
            matches[k] = current[0]
    if not matches:
        st.caption("Earlier alternatives matched reported figures, but this draft lacks a checked baseline "
                   "with the same two distinct predictions and window. No change replayed.")
        return
    st.markdown("**What if the earlier alternative holds again?**")
    st.caption("Among the four most recent comparable estimates, these results matched only the alternative "
               "direction. That alone cannot establish the cause. Replay the signed dollar change on the draft "
               "baseline. The company’s scale may have changed. This is a sensitivity test.")
    for key, base in matches.items():
        _replay(st, cases[key], draft, base, income=income)
    if ask:
        _question(st, draft, [cases[k] for k in picked if k in matches])
