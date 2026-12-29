"""Reconcile a thesis condition, locked amount and review rule against one verified 10-Q."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_passage_review as local, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_expectations import MatchedEstimate
from src.holdings_explanation_search import _RISING
from src.holdings_reading_plan import start
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _accepted
from src.holdings_thesis_filings import FiledTest, filing_prediction


@dataclass(frozen=True)
class Comparison:
    test: FiledTest
    estimate: MatchedEstimate
    condition: str
    recorded: str
    accepted: str

    def meets(self, value):
        return value > self.test.before if self.test.expected_up else value < self.test.before

    @property
    def status(self):
        expected = self.meets(self.estimate.target)
        if self.meets(self.estimate.reported):
            return "Anticipated" if expected else "Unexpected trigger"
        return "Expected trigger absent" if expected else "No trigger"

    @property
    def rule(self):
        return {True: "Flagged", False: "Quiet", None: "No rule"}[
            self.estimate.entry.test_result(self.estimate.reported)]

    @property
    def inside(self):
        e = self.estimate.entry
        if not e.low_usd:
            return "No range"
        count = sum(self.meets(Decimal(amount)) for amount in (e.low_usd, e.high_usd))
        return ("None", "Part", "All")[count]


def match(key, item, test, context):
    review = item.estimates
    prediction = filing_prediction(item.condition) if item.condition else None
    if (key in context["incomplete"] or not review or review.gap or not prediction or not item.condition_at
            or not test or test.subject not in ("revenue", "net sales", "net income")):
        return
    subject, verb, window = prediction
    accepted = _accepted((subject, verb in _RISING, window), test, context["inventories"].get(key))
    if (not accepted or not item.condition_at < accepted <= context["now"] or review.accepted_at != accepted
            or (review.end, review.source_url) != test.sources[1]):
        return
    basis = "NetIncomeLoss" if subject == "net income" else test.revenue_basis
    candidates = [f for f in review.figures if f.basis == basis]
    if len(candidates) != 1:
        return
    figure = candidates[0]
    entry = figure.entry
    prior = _utc_timestamp(test.prior_accepted_at)
    locked = _utc_timestamp(entry.saved_at)
    if ((entry.ticker, entry.sec_cik) != key or (entry.start, entry.end) != (test.starts[1], review.end)
            or figure.reported != test.after or not prior or not locked or not prior < locked < accepted
            or not prior < item.condition_at or item.condition_at.date().isoformat() >= entry.end):
        return
    return Comparison(test, figure, item.condition, item.condition_at.isoformat(), accepted.isoformat())


def _challenge(st, row, token):
    entry = row.estimate.entry
    if not entry.reason or not entry.alternative or entry.reason.casefold() == entry.alternative.casefold():
        return
    if not st.checkbox("Challenge my two locked explanations on this Mac", key=token+"-challenge"):
        return
    test = row.test
    day = _utc_timestamp(row.accepted).date()
    passages = {
        "A": (day, f"{test.subject.capitalize()} {test.period} · Prior {view.exact_usd(test.before)} · "
              f"Reported {view.exact_usd(test.after)}.", ""),
        "B": (day, f"{test.subject.capitalize()} for {entry.end} · My locked estimate "
              f"{view.exact_usd(row.estimate.target)} · Reported {view.exact_usd(test.after)}.", ""),
    }
    st.text(f"Original · {entry.reason}\nAlternative · {entry.alternative}", width="stretch")
    for label, (date, text, _) in passages.items():
        st.text(f"{label} · {date} · {text}", width="stretch")
    st.caption("Both comparisons use the same filing. On request, only the two explanations and dated lines "
               "above go to Apple’s on-device model. It can choose a question or abstain. You decide what to revise.")
    state = "hp-thesis-forecast-challenge"
    ticket = _scope(token, passages)
    if st.button("Ask this Mac which comparison to question", key=ticket+"-ask"):
        st.session_state[state] = ticket, local.select_passage(entry.reason, entry.alternative, passages)
    saved, answer = st.session_state.get(state, (None, None))
    if saved == ticket:
        if isinstance(answer, tuple) and answer[0] in passages and answer[1] in local._TESTS:
            prompt, task = local._TESTS[answer[1]]
            st.text(f"Question about comparison {answer[0]} · {prompt}\n{task}", width="stretch")
        else:
            st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))


def render(st, profile, index, states, values, as_of, reports, comparisons, context):
    if not comparisons or not reports:
        return
    held = {p.identity for p in profile.positions}
    possible = {(i.ticker, i.sec_cik): item for i, item, _ in reports
                if item.estimates and (i.ticker, i.sec_cik) in held & comparisons.keys()}
    if not possible or not st.checkbox("Did my forecasts anticipate a thesis warning?",
                                       key=_scope("thesis-forecast", profile.revision)):
        return
    rows = {}
    for key, item in possible.items():
        if row := match(key, item, comparisons[key], context):
            rows[key[0]] = row
    st.caption("Compare the active thesis condition with the locked dollar estimate for exactly the same "
               "reported amount. A trigger means the result moved in the direction you asked to revisit. "
               "It does not settle the thesis. The dollar rule is evaluated separately.")
    unknown = sorted(k[0] for k in held if k[0] not in rows)
    if unknown:
        st.caption("No matched test · " + ", ".join(unknown) + ". Check the two original filings, pre-close "
                   "dates and exact revenue or net income definition. Margin tests require different inputs.")
    if not rows:
        return
    listing = []
    silent = set()
    for name, row in rows.items():
        figure = row.estimate
        if row.meets(figure.reported) and row.rule == "Quiet":
            silent.add(name)
        listing.append((name, figure.entry.end, row.test.subject.capitalize(), row.test.period,
                        row.status, row.inside, row.rule))
    fields = ("Holding", "End", "Measure", "Window", "vs locked point", "Range triggering review", "Dollar rule")
    st.html(view._wrap(view._table("Thesis conditions against locked expectations", fields, listing)))
    st.caption("Range shows how much of your locked interval met the thesis condition. Equality with the prior "
               "amount never counts as a rise or fall. The point may have been locked before the condition.")
    if silent:
        weight = (f" · {scenario_weight(stock_exposure(values, silent)[1])} of all stocks at {as_of} closes"
                  if values and silent <= values.keys() else "")
        st.text("Thesis warning with a quiet dollar rule · " + ", ".join(sorted(silent)) + weight, width="stretch")
    order = sorted(rows, key=lambda n: (n not in silent, rows[n].status != "Unexpected trigger", n))
    name = st.selectbox("Trace a thesis warning or forecast", order, key=_scope(profile.revision, order, "point"))
    row = rows[name]
    token = _scope("thesis-forecast", profile.revision, name, row)
    t, figure = row.test, row.estimate
    entry = figure.entry
    st.text(f"Thesis condition · {row.recorded} · {row.condition}\n"
            f"Locked · {entry.saved_at} · {figure.label} · {view.exact_usd(figure.target)}\n"
            f"{entry.range_label or 'No range'} · {entry.test_label() or 'No dollar rule'}", width="stretch")
    if _utc_timestamp(row.recorded) >= _utc_timestamp(entry.saved_at):
        st.caption("The condition did not precede the lock. Only the numbers can be compared.")
    st.text(f"Filed · {row.accepted} · {t.result}\nReported less locked · "
            f"{view.exact_usd(figure.difference, signed=True)}", width="stretch")
    for start_date, (end, url) in zip(t.starts, t.sources, strict=True):
        st.link_button(f"{name} · Check 10-Q {start_date} to {end}", url, key=token+end)
    _challenge(st, row, token)
    related = [q for q in index.values() if name in q.holdings and states[q.topic] != "Read"]
    if related:
        related.sort(key=lambda q: (q.kind not in ("quarter", "thesis"), states[q.topic] == "Later"))
        st.text(f"Unread questions for {name}\n" + "\n".join(f"{states[q.topic]} · {q.title}" for q in related),
                width="stretch")
        start(st, profile.revision, related, states, values, as_of, f"Review these questions for {name}", detail=token)
