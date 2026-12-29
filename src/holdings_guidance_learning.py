"""Paired error comparisons with the same pre-lock alternatives on every matched quarter."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_guidance as guidance, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_estimate_benchmark import _pp
from src.holdings_forecast_offsets import _money

OPEN = "Does my advantage over the DCF and guidance rely on one forecast?"
TITLE = "Average error saved on the same quarters"
DETAIL = "What happens without each forecast?"
ISSUERS = "What happens without each holding?"
HELD = "Model comparisons missing original guidance"
ALL = "All matched"
DIRECTIONS = ("Above guidance", "Below guidance", "Inside guidance")
FIELDS = ("Quarters", "vs DCF", "vs nearest", "vs midpoint", "vs farthest", "Average error")


@dataclass(frozen=True)
class Comparison:
    model: Fraction
    nearest: Fraction
    middle: Fraction
    farthest: Fraction

    @property
    def values(self):
        return self.model, self.nearest, self.middle, self.farthest

    @property
    def verdict(self):
        if min(self.model, self.nearest) > 0:
            return "Ahead of both"
        if max(self.model, self.farthest) < 0:
            return "Behind both"
        if self.nearest < 0 < self.farthest:
            return "Depends on range"
        return "Mixed or tied"

    def show(self):
        return (*map(_pp, self.values), self.verdict)


def compare(row, guide):
    low, high, actual = map(Fraction, (guide.low, guide.high, row.actual))
    nearest = min(max(actual, low), high)
    farthest = max((low, high), key=lambda p: abs(p-actual))
    scale = 100 / Fraction(row.previous)
    return Comparison(row.advantage, *(row.gain(p)*scale for p in (nearest, (low+high)/2, farthest)))


def average(items):
    return Comparison(*(sum(column)/len(column) for column in zip(*(v.values for v in items), strict=True)))


def direction(row, guide):
    point = Fraction(row.entry.usd)
    return DIRECTIONS[0] if point > Fraction(guide.high) else (
        DIRECTIONS[1] if point < Fraction(guide.low) else DIRECTIONS[2])


def exclusions(results, group):
    """Omit one entire group at a time while keeping every baseline paired."""
    rows = {}
    for name in dict.fromkeys(group.values()):
        others = [v for key, v in results.items() if group[key] != name]
        if others:
            rows[name] = len(others), average(others)
    return rows


def _sensitivity(st, results, group, title, original):
    omitted = exclusions(results, group)
    if not omitted:
        return
    changes = [name for name, (_, item) in omitted.items() if item.verdict != original.verdict]
    rows = [(name, size, *item.show()) for name, (size, item) in omitted.items()]
    st.html(view._wrap(view._table(title, ("Left out", *FIELDS), rows)))
    if changes:
        st.caption("The conclusion changes when you leave out " + " or ".join(changes) + ".")
    else:
        st.caption("The conclusion holds across these omissions.")


def render(st, root, scores, token):
    if not st.checkbox(OPEN, key=token+"-guidance-history"):
        return
    try:
        records, _ = guidance.saved_guidance(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Check the private guidance history. The model comparison remains available.")
        return
    pairs, held = {}, []
    for label, row in scores.items():
        guide = guidance._at_lock(records, row.entry)
        if not guide or guide.withdrawn:
            held.append((label, "Withdrawn at lock" if guide else "No matching range recorded before lock"))
        else:
            pairs[label] = guide
    st.caption(f"{len(pairs)} of {len(scores)} verified model comparisons have guidance recorded before lock. "
               "Each quarter counts once. A holding with more matched quarters has more influence.")
    if held:
        st.html(view._wrap(view._table(HELD, ("Holding and end", "Reason"), held)))
    if not pairs:
        return
    categories = {label: direction(scores[label], g) for label, g in pairs.items()}
    scope = _scope(token, pairs)
    options = [ALL, *(d for d in DIRECTIONS if d in categories.values())]
    choice = st.radio("Where was my estimate at lock?", options, horizontal=True, key=scope+"-side")
    results = {label: compare(scores[label], guide) for label, guide in pairs.items()
               if choice == ALL or categories[label] == choice}
    mean = average(results.values())
    st.html(view._wrap(view._table(TITLE, FIELDS, [(len(results), *mean.show())])))
    st.caption("Positive values mean less absolute error in year-over-year sales growth, in percentage points. "
               "Ahead of both requires a smaller average miss than the DCF and even the closest in-range values. "
               "Behind both requires a larger miss than the DCF and even the farthest values. The nearest and "
               "farthest points use hindsight. The midpoint is calculated from recorded bounds.")
    if len(results) == 1:
        st.caption("Only one comparable quarter. There is no remaining sample if you remove it.")
    else:
        _sensitivity(st, results, {k: k for k in results}, DETAIL, mean)
        issuers = {k: scores[k].entry.ticker for k in results}
        if 1 < len(set(issuers.values())) < len(results):
            _sensitivity(st, results, issuers, ISSUERS, mean)
    st.caption("These are observations from matched filings. Quarters can share business risks and fiscal years "
               "can differ across holdings. This check cannot establish forecasting skill.")
    selected = st.selectbox("Inspect a matched forecast", tuple(results), key=_scope(scope, choice))
    row, guide = scores[selected], pairs[selected]
    st.text(f"{categories[selected]} · Locked {row.entry.saved_at} · {_money(row.entry.usd)}\n"
            f"DCF saved {row.saved} · {_money(row.original)} · Filed {_money(row.actual)}\n"
            f"Guidance published {guide.published} · Recorded {guide.saved_at} · {guide.interval}\n{guide.wording}",
            width="stretch")
    if row.entry.reason:
        st.text("Original reasoning · " + row.entry.reason, width="stretch")
    with st.container(horizontal=True):
        st.link_button("Open recorded guidance source", guide.source, key=scope+"-source")
        if st.button("Trace this forecast below", key=scope+"-trace-forecast"):
            st.session_state[token+"-trace"] = selected
