"""Challenge an out-of-range result with a comparable company's range and original filing."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, localcontext
from fractions import Fraction

from src import holdings_passage_review as local, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_expectations import Expectation
from src.holdings_thesis_filings import _SALES


@dataclass(frozen=True)
class Report:
    entry: Expectation
    observation: journal.Observation
    accepted: datetime

    @property
    def miss(self):
        return self.entry.range_distance(self.observation.test.after)

    @property
    def limits(self):
        test, row = self.observation.test, self.entry
        if not test.before:
            return None
        return tuple((Fraction(value)-Fraction(row.usd))/abs(Fraction(test.before))
                     for value in (row.low_usd, test.after, row.high_usd))

    def passage(self):
        row, test = self.entry, self.observation.test
        text = (f"{row.basis} · Quarter {row.start} to {row.end}. "
                f"Reported {view.exact_usd(test.after)} against my locked estimate {view.exact_usd(Decimal(row.usd))} "
                f"and range {view.exact_usd(Decimal(row.low_usd))} to {view.exact_usd(Decimal(row.high_usd))}. "
                f"Previous comparison quarter ended {test.sources[0][0]} · {view.exact_usd(test.before)}.")
        return self.accepted.date(), text, ""


def pairs(plan, verified, context):
    reports = []
    for link, obs, result in verified:
        entry = result.entry
        if (not entry.low_usd or not journal.matches_prediction(plan, link.identity, entry.basis)
                or entry.basis in _SALES and min(Decimal(entry.low_usd), obs.test.after, obs.test.before) < 0):
            continue
        anchor = original_period_filing(context["inventories"][link.identity], link.end)
        accepted = _utc_timestamp(anchor["accepted_at"]) if anchor else None
        if not accepted or accepted > context["now"] or _utc_timestamp(entry.saved_at) >= accepted:
            continue
        reports.append(Report(entry, obs, accepted))
    for a in reports:
        if not a.miss:
            continue
        for b in reports:
            if (a.entry.ticker != b.entry.ticker and a.entry.basis == b.entry.basis
                    and journal.matched_tests(a.observation.test, b.observation.test)
                    and max(_utc_timestamp(x.saved_at) for x in (a.entry, b.entry, plan)) < min(a.accepted, b.accepted)):
                yield a, b


def classify(amount, band):
    return "Below" if amount < band[0] else "Above" if amount > band[2] else "Inside"


def _display(rate):
    with localcontext() as ctx:
        ctx.prec = 64
        return view.pct(Decimal(rate.numerator)*100 / rate.denominator)


def _sensitivity(st, a, b):
    if not a.limits or not b.limits:
        st.caption("Cannot compare range widths against a zero baseline. Check the reported dollars instead.")
        return
    rows = []
    for own, other in ((a, b), (b, a)):
        low, error, high = own.limits
        rows.append((own.entry.ticker, _display(low), _display(error), _display(high),
                     classify(error, own.limits), classify(error, other.limits)))
    fields = ("Holding", "Lower allowance", "Reported error", "Upper allowance", "Own band", "Other band")
    st.html(view._wrap(view._table("Would the other forecast band change the result?", fields, rows)))
    st.caption("Each amount is measured from its own locked point as a percentage of the absolute earlier "
               "10-Q amount. The last column swaps only those allowances. Both endpoints count as inside. "
               "The classifications use unrounded values. Different confidence levels may explain different widths.")


def _question(st, pair, excerpts, token):
    entry = pair[0].entry
    if not entry.reason or not entry.alternative or entry.reason.casefold() == entry.alternative.casefold():
        st.caption("No distinct locked explanations for the missed forecast. Check the two filings manually.")
        return
    st.text(f"{entry.ticker} · My locked explanation · {entry.reason}\nAlternative · {entry.alternative}",
            width="stretch")
    st.caption("Only the two dated comparisons above and these two explanations go to the on-device model on "
               "request. It can select a question or abstain. A related company’s result cannot establish cause.")
    state = "hp-paired-miss-choice"
    if st.button("Ask this Mac which filing challenges my forecast", key=token+"-ask"):
        st.session_state[state] = token, local.select_passage(entry.reason, entry.alternative, excerpts)
    saved, answer = st.session_state.get(state, (None, None))
    if saved != token:
        return
    if not isinstance(answer, tuple) or answer[0] not in excerpts or answer[1] not in local._TESTS:
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))
        return
    code, angle = answer
    selected = pair["AB".index(code)].entry
    st.text(f"Question about {code} · {selected.ticker} · {selected.end}\n" +
            "\n".join(local._TESTS[angle]), width="stretch")


def render(st, plan, verified, context, prefix):
    if (len(verified) < 2 or not any(result.entry.low_usd and result.entry.range_distance(obs.test.after)
                                    for _, obs, result in verified)
            or not st.checkbox("Compare a missed range with another holding", key=prefix+"-miss")):
        return
    choices = list(pairs(plan, verified, context))
    if not choices:
        st.caption("Need one miss and two ranges locked before either filing. Recheck dates, definitions, "
                   "comparable windows and changed evidence.")
        return
    selection = st.selectbox("Missed forecast and comparison", range(len(choices)),
                             format_func=lambda i: " vs ".join(r.entry.ticker for r in choices[i]),
                             key=_scope(prefix, choices))
    pair = choices[selection]
    excerpts = {k: r.passage() for k, r in zip("AB", pair, strict=True)}
    token = _scope(prefix, pair, excerpts)
    for k, report in zip("AB", pair, strict=True):
        row = report.entry
        chance = f" · Confidence {row.range_confidence}%" if row.range_confidence else ""
        st.text(f"{k} · {row.ticker} · Locked {row.saved_at}{chance}\n{excerpts[k][0]} · {excerpts[k][1]}",
                width="stretch")
        for end, source in report.observation.test.sources:
            st.link_button(f"{row.ticker} · Verify comparison · {end}", source, key=_scope(token, k, end))
    _sensitivity(st, *pair)
    _question(st, pair, excerpts, token)
    name = pair[0].entry.ticker
    if st.button(f"Review my {name} judgment below", key=token+"-review"):
        return name
