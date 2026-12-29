"""Check if two separately dated investigations can share one quarterly result."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import product

from src import holdings_passage_review as local, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_explanation_ranges import Predictions, _label
from src.holdings_judgment_history import _matches
from src.holdings_thesis_filings import filing_prediction


_SIDES = ("Original", "Alternative")
_PAIRS = tuple(product(range(2), repeat=2))


def _level(link, pair):
    """Predictions refer to levels even when the challenge directions or baselines differ."""
    return link.identity, link.start, link.end, filing_prediction(link.test)[0], pair.basis


def shared(first, second):
    if first == second or not isinstance(second, journal.RangeInvestigation):
        return ()
    by_level = {_level(link, pair): (link, pair)
                for link, pair in zip(second.links, second.predictions, strict=True)}
    return tuple((link, pair, *other) for link, pair in zip(first.links, first.predictions, strict=True)
                 if (other := by_level.get(_level(link, pair))))


def _band(pair, side):
    return pair.values[side*2:side*2+2]


def _range(low, high):
    return f"{low:,f} to {high:,f}"


@dataclass(frozen=True)
class Comparison:
    link: journal.Link
    first: Predictions
    second: Predictions
    filed: str
    value: Decimal | None = None
    accepted: date | None = None
    url: str = ""
    evidence: tuple = ()

    def bounds(self, i, j):
        a, b = _band(self.first, i)
        c, d = _band(self.second, j)
        return max(a, c), min(b, d)

    def interval(self, i, j):
        low, high = self.bounds(i, j)
        if low > high:
            unit = " pp" if self.link.test.startswith("Operating margin ") else " USD"
            return f"Gap · {low-high:,f}{unit}"
        return f"Only {low:,f}" if low == high else _range(low, high)

    def outcome(self, i, j):
        if self.value is None:
            return "Unknown"
        left, right = _band(self.first, i), _band(self.second, j)
        return {(True, True): "Both", (True, False): "First only", (False, True): "Second only",
                (False, False): "Neither"}[left[0] <= self.value <= left[1], right[0] <= self.value <= right[1]]


def _compare(row, other, latest, readings, context):
    left, first, right, second = row
    a, previous = readings[left.ticker]
    b = journal.observe(other, right, **context)
    prior = latest.get((journal.reference(other), right.identity))
    if (previous and not _matches(a, previous, left, context)) or (prior and not _matches(b, prior, right, context)):
        return Comparison(left, first, second, "Recheck changed evidence")
    if not a or not b:
        return Comparison(left, first, second, "Awaiting both comparisons")
    anchor = original_period_filing(context["inventories"][left.identity], left.end)
    accepted = _utc_timestamp(anchor["accepted_at"]) if anchor else None
    if (not accepted or a.test.sources[-1] != b.test.sources[-1] or a.test.after != b.test.after
            or any(test.starts[-1] != left.start or test.sources[-1][0] != left.end
                   for test in (a.test, b.test))):
        return Comparison(left, first, second, "Recheck original filing")
    amount, fit = first.assess(left, a.test)
    other_amount, other_fit = second.assess(right, b.test)
    if fit.startswith("Unknown") or other_fit.startswith("Unknown"):
        return Comparison(left, first, second, "Recheck definition")
    if other_amount.startswith("Just "):
        amount = other_amount
    return Comparison(left, first, second, amount, a.test.after, accepted.date(), a.test.sources[-1][1],
                      (a.evidence, b.evidence))


def _summary(rows, i, j):
    conflicts = [r.link.ticker for r in rows if r.bounds(i, j)[0] > r.bounds(i, j)[1]]
    common = "No overlap · " + ", ".join(conflicts) if conflicts else "Possible"
    outcomes = [r.outcome(i, j) for r in rows]
    result = ("Incomplete" if "Unknown" in outcomes else
              "Fits both across shared figures" if all(s == "Both" for s in outcomes) else "Outside at least one")
    return _SIDES[i], _SIDES[j], common, result


def _question(st, rows, first, second, i, j, scope):
    if any(row.value is None for row in rows) or first.casefold() == second.casefold():
        return
    ticket = _scope(scope, i, j, rows)
    if not st.checkbox("Challenge these two explanations with the shared results", key=ticket+"-preview"):
        return
    choices = {}
    for code, row in zip("AB", rows):
        link = row.link
        text = (f"{link.start} to {link.end} · {_label(link, row.first.basis)} · "
                f"First {_range(*_band(row.first, i))} · Second {_range(*_band(row.second, j))} · "
                f"Filed {row.filed} · Fits {row.outcome(i, j)}")
        choices[code] = row.accepted, text, ""
        st.text(f"{code} · {link.ticker} · Accepted {row.accepted} UTC\n{text}", width="stretch")
    st.caption("The on-device model can choose a result to question or abstain. Only the two selected explanations "
               "and dated comparisons are sent to the local model. No company labels, links or notes are added. "
               "No cloud fallback.")
    state = "hp-two-investigations"
    if st.button("Ask this Mac for a question about the shared results", key=ticket+"-ask"):
        st.session_state[state] = ticket, local.select_passage(first, second, choices)
    last, answer = st.session_state.get(state, (None, None))
    if last != ticket:
        return
    if isinstance(answer, tuple) and answer[0] in choices and answer[1] in local._TESTS:
        code, angle = answer
        st.text(f"Question for {code} · {rows['AB'.index(code)].link.ticker}\n" +
                "\n".join(local._TESTS[angle]), width="stretch")
    else:
        st.caption(local._HOLDS.get(answer, local._HOLDS["unavailable"]))


def compare_investigations(st, profile, plan, plans, latest, readings, context, prefix):
    matches = {ref: common for ref, other in reversed(plans.items()) if (common := shared(plan, other))}
    if not matches or not st.checkbox("Can two investigations fit the same results?", key=prefix+"-compare"):
        return
    options = list(matches)

    def label(ref):
        other = plans[ref]
        return f"{options.index(ref)+1} · {other.event} · {other.saved_at[:10]}"

    ref = st.selectbox("Second investigation", options, format_func=label, key=_scope(prefix, options))
    other = plans[ref]
    scope = _scope(prefix, ref)
    rows = tuple(_compare(row, other, latest, readings, context) for row in matches[ref])
    st.text(f"Second investigation · Saved {other.saved_at}\nOriginal · {other.event}\nAlternative · {other.question}",
            width="stretch")
    st.caption(f"Comparing {len(rows)} shared figures from {len(plan.links)} in the first investigation and "
               f"{len(other.links)} in the second. Only identical companies, dates, measures and definitions count. "
               "The comparison uses predicted levels. Growth directions and other holdings stay separate.")
    fields = ("First", "Second", "Can the ranges overlap for every shared figure?", "Filed results")
    st.html(view._wrap(view._table("Compatibility across investigations", fields,
                                  [_summary(rows, *pair) for pair in _PAIRS])))
    i, j = st.selectbox("Inspect a combination", _PAIRS, key=scope+"-combination",
                        format_func=lambda pair: f"First · {_SIDES[pair[0]]} / Second · {_SIDES[pair[1]]}")
    first, second = (plan.event, plan.question)[i], (other.event, other.question)[j]
    st.text(f"First · {first}\nSecond · {second}", width="stretch")
    details = [(r.link.ticker, _label(r.link, r.first.basis), _range(*_band(r.first, i)), _range(*_band(r.second, j)),
                r.interval(i, j), r.filed, r.outcome(i, j)) for r in rows]
    fields = ("Holding", "Measure", "First", "Second", "Shared level or gap", "Filed", "Fits")
    link = rows[0].link
    st.caption(f"Quarter from {link.start} to {link.end}. Both endpoints count. Margin gaps are percentage points.")
    st.html(view._wrap(view._table("Shared prediction levels", fields, details)))
    with st.container(horizontal=True):
        for row in rows:
            if row.url:
                st.link_button(f"{row.link.ticker} · 10-Q · Accepted {row.accepted} UTC", row.url,
                               key=scope+"-source-"+row.link.sec_cik)
    if any(r.bounds(i, j)[0] > r.bounds(i, j)[1] for r in rows):
        st.text("Which assumption would need to change for a single result to fit both ranges?")
    else:
        st.text("What independent observation could distinguish these explanations inside the overlap?")
    st.caption("Incompatible ranges cannot both contain one reported value. This does not establish a cause "
               "or change either judgment.")
    _question(st, rows, first, second, i, j, scope)
    st.button("Open the second investigation", key=scope+"-open", on_click=st.session_state.update,
              args=({"hp-portfolio-focus": (profile.revision, ref, link.identity)},))
