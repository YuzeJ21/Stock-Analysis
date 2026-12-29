"""Test one explanation against linked sales surprises with opposing profit results."""
from fractions import Fraction
from itertools import combinations
from math import ceil

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_estimate_benchmark import _amount, _pp
from src.holdings_forecast_offsets import _money
from src.holdings_profit_followup import series
from src.holdings_shared_theses import ask_about_results

TITLE = "What if the same margin change applied to both companies?"
SELECT = "Review a shared sales surprise with opposite profit results"
ASK = "Compare these four filed observations on this Mac"
BUTTON = "Ask this Mac about the different profit results"
TREND = "Which company improved its margin more, and did that change?"
WAIT = "The next quarter needs comparable sales and operating profit for both companies before the comparison can continue."


def _side(first, second):
    return 1 if min(first, second) > 0 else -1 if max(first, second) < 0 else 0


def sales(case):
    return _side(case.sales-case.mine, case.sales-case.model)


def result(case, move):
    income = case.sales*(case.prior_margin + move)
    return _side(income-case.mine*case.prior_margin, income-case.model*case.prior_margin)


def change(case):
    return case.margin_effect/case.sales


def required(case):
    goal = max(case.mine*case.prior_margin, case.model*case.prior_margin)
    return goal/case.sales-case.prior_margin


def matches(groups, filed, cases):
    for number, group in enumerate(groups, 1):
        stamp = _utc_timestamp(group.saved_at)
        links = [link.identity for link in group.links if link.identity in cases and link.identity in filed]
        for left, right in combinations(links, 2):
            a, b = (filed[k].result for k in (left, right))
            if (a.entry.basis != b.entry.basis or a.prior.period.duration != b.prior.period.duration
                    or a.report.period.duration != b.report.period.duration):
                continue
            locks = [_utc_timestamp(r.entry.saved_at) for r in (a, b)]
            if not stamp < min(locks) or max(locks) >= min(a.report.accepted_at, b.report.accepted_at):
                continue
            x, y = cases[left], cases[right]
            if sales(x)*sales(y) == 1 and result(x, change(x))*result(y, change(y)) == -1:
                yield number, left, right


def aligned(first, second):
    """Keep only uninterrupted paired reports that followed both preceding disclosures."""
    if first.entry.basis != second.entry.basis or first.report.identity == second.report.identity:
        return
    through = None
    for a, b in zip(series(first), series(second)):
        dates = a.current.accepted_at, b.current.accepted_at
        if (a.prior.period.duration != b.prior.period.duration or a.current.period.duration != b.current.period.duration
                or through and min(dates) <= through):
            return
        yield a, b
        through = max(dates)


def compared(opening, gap):
    if not gap:
        return "Tied"
    if not opening:
        return "Separated after tie"
    if gap*opening < 0:
        return "Reversed"
    if gap == opening:
        return "Unchanged gap"
    return "Narrowed" if abs(gap) < abs(opening) else "Widened"


def follow(st, first, second, scope):
    pairs = tuple(aligned(first, second))
    if len(pairs) < 2:
        st.caption(WAIT)
        return
    x, y = first.entry.ticker, second.entry.ticker
    rows = []
    for i, (a, b) in enumerate(pairs):
        gap = change(a)-change(b)
        if not i:
            opening = gap
        leader = x if gap > 0 else y if gap < 0 else "Tie"
        rows.append((a.current.period.end, _pp(100*change(a)), _pp(100*change(b)), _pp(100*gap),
                     leader, compared(opening, gap) if i else "Opening"))
    columns = ("Quarter end", x+" Δ", y+" Δ", x+" minus "+y, "Higher Δ", "Vs opening")
    st.html(view._wrap(view._table(TREND, columns, rows)))
    st.caption("Δ is the year-over-year change in operating margin. The higher change can be a smaller decline. "
               "Each gap uses unrounded figures and compares with the opening quarter. Later rows test persistence "
               "within the same model year. They do not score new forecasts or establish why margins changed.")
    if len(pairs)-1 < max(len(first.following), len(second.following)):
        st.caption(WAIT)
    with st.expander("Trace later margin changes to the paired filings"):
        for pair in pairs[1:]:
            for item in pair:
                for report, sales_usd, income in ((item.prior, item.base, item.earlier),
                                                  (item.current, item.sales, item.income)):
                    label = f"{report.identity[0]} · {report.period.start} to {report.period.end}"
                    st.text(f"{label} · Sales {_money(sales_usd)} · Operating income {_money(income)} · "
                            f"Accepted {report.accepted_at.date()} UTC", width="stretch")
                    st.link_button(label+" · Filed 10-Q", report.period.source_url, key=_scope(scope, label))


def render(st, groups, filed, cases, token):
    pairs = tuple(matches(groups, filed, cases))
    if not pairs:
        return
    scope = _scope(token, groups, pairs)
    number, left, right = st.selectbox(SELECT, pairs, key=scope+"-compare",
                                       format_func=lambda p: f"#{p[0]} · {p[1][0]} and {p[2][0]}")
    group, x, y = groups[number-1], cases[left], cases[right]
    scope = _scope(scope, number, left, right, x, y)
    direction = "above" if sales(x) > 0 else "below"
    st.text(f"Both sales results were {direction} their locked estimates and model allocations. "
            f"One profit result was above both benchmarks and the other below both.\n"
            f"Shared explanation saved {group.saved_at} · {group.event}", width="stretch")
    words = {-1: "Below both", 1: "Above both", 0: "Mixed or tied"}
    rows, observations, labels = [], {}, {}
    for key, case, code in ((left, x, "First"), (right, y, "Second")):
        rows.append((key[0], _pp(change(case)*100), _pp(required(case)*100), words[result(case, change(case))],
                     words[result(case, change(x))], words[result(case, change(y))]))
        score = filed[key].result
        for q, amount, profit in ((score.prior, case.previous, case.before), (score.report, case.sales, case.actual)):
            tag = "ABCD"[len(observations)]
            label = f"{key[0]} · {q.period.end}"
            text = (f"{code} company reported {view.exact_usd(_amount(amount))} in sales and "
                    f"{view.exact_usd(_amount(profit))} in operating income for {q.period.start} to {q.period.end}.")
            labels[tag] = label
            observations[tag] = q.accepted_at.date(), text, q.period.source_url
    fields = ("Company", "Actual Δ", "Δ to meet both", "Filed profit", f"With {left[0]} Δ", f"With {right[0]} Δ")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    hurdle = Fraction(ceil(max(required(x), required(y))*10000), 100)
    st.caption(f"On a 0.01 percentage point grid, both companies would meet or exceed their profit benchmarks "
               f"at {_pp(hurdle)} or higher. Each keeps its own prior margin and reported sales. "
               "The scenarios apply a common percentage-point change. They cannot establish a common cause.")
    with st.expander("Trace both locks and the four reported results"):
        for k in (left, right):
            s = filed[k].result
            st.text(f"{k[0]} · Model saved {s.saved} · {_money(s.original)} · "
                    f"Locked {s.entry.saved_at} · {_money(s.entry.usd)}", width="stretch")
        for tag, (day, text, source) in observations.items():
            st.text(f"{tag} · Accepted {day} UTC · {text}", width="stretch")
            st.link_button(labels[tag]+" · Original filing", source, key=scope+"-source-"+tag)
    scores = filed[left].result, filed[right].result
    follow(st, *scores, scope)
    if not st.checkbox(ASK, key=scope+"-ask"):
        return group, scores, scope
    st.caption(f"First company · {left[0]}. Second company · {right[0]}. Only the editable explanations and "
               "the four dated statements above go to the on-device model when asked. It can choose a question "
               "or abstain. The comparisons and calculations stay fixed.")
    ask_about_results(st, scope, observations, labels, "My explanation for both profit outcomes",
                      BUTTON, "hp-shared-profit-question", drafts=(group.event, ""))
    return group, scores, scope
