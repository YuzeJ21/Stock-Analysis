"""Find compatible choices across a connected set of two-explanation research questions."""
from collections import defaultdict, deque
from dataclasses import dataclass
from itertools import pairwise

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_explanation_consistency import _SIDES, _band, _level, _range
from src.holdings_explanation_ranges import _label
from src.holdings_judgment_history import _matches


def _levels(plan):
    return {_level(link, pair): (link, pair) for link, pair in zip(plan.links, plan.predictions, strict=True)}


def connected(plan, plans):
    """Follow exact issuer, fiscal interval, measure and definition matches, including indirect links."""
    by_level = defaultdict(list)
    levels = {}
    for ref, candidate in plans.items():
        if isinstance(candidate, journal.RangeInvestigation) and candidate.links[0].end == plan.links[0].end:
            levels[ref] = _levels(candidate)
            for level in levels[ref]:
                by_level[level].append(ref)
    todo = [journal.reference(plan)]
    seen = set()
    while todo:
        ref = todo.pop()
        if ref in seen:
            continue
        seen.add(ref)
        for level in levels[ref]:
            todo.extend(by_level.pop(level, ()))
    return {ref: row for ref, row in levels.items() if ref in seen}


def _graph(options, results):
    """Disjoint intervals forbid one pair of sides. Choosing either implies the opposite of the other.

    One-dimensional closed intervals have a shared point exactly when all pairs overlap.
    Store implications as bit sets. Each adjacent pair of bits denotes a question's two sides.
    """
    graph = [0] * len(options)
    by_level = defaultdict(list)
    for node, ranges in enumerate(options):
        for level, (low, high) in ranges.items():
            by_level[level].append((low, high, node))
            if level in results and not low <= results[level] <= high:
                graph[node] |= 1 << (node ^ 1)
    for intervals in by_level.values():
        ended = deque(sorted((high, j) for _, high, j in intervals))
        expired = 0
        for low, _, i in sorted(intervals):
            while ended and ended[0][0] < low:
                _, j = ended.popleft()
                expired |= 1 << (j ^ 1)
            graph[i] |= expired & ~(1 << i)
        started = deque(sorted(((low, j) for low, _, j in intervals), reverse=True))
        future = 0
        for _, high, i in sorted(intervals, key=lambda row: -row[1]):
            while started and started[0][0] > high:
                _, j = started.popleft()
                future |= 1 << (j ^ 1)
            graph[i] |= future & ~(1 << i)
    return graph


def _chain(graph, start):
    """Shortest explanation for how this choice would rule itself out."""
    pending, prior = deque([start]), {start: None}
    while pending:
        node = pending.popleft()
        edges = graph[node]
        while edges:
            bit = edges & -edges
            edges ^= bit
            other = bit.bit_length()-1
            if other in prior:
                continue
            prior[other] = node
            if other == start ^ 1:
                route = []
                while other is not None:
                    route.append(other)
                    other = prior[other]
                return tuple(reversed(route))
            pending.append(other)
    raise ValueError("No conflict path")


@dataclass(frozen=True)
class Answer:
    example: tuple
    forced: tuple
    conflicts: tuple


def choices(levels):
    return [{level: _band(pair, side) for level, (_, pair) in definitions.items()}
            for definitions in levels.values() for side in (0, 1)]


def implications(options, results):
    graph = _graph(options, results)
    reach = [bits | (1 << i) for i, bits in enumerate(graph)]
    for i, outgoing in enumerate(reach):
        via = 1 << i
        for j, bits in enumerate(reach):
            if bits & via:
                reach[j] |= outgoing
    impossible = [bool(bits & (1 << (i ^ 1))) for i, bits in enumerate(reach)]
    return graph, reach, impossible


def solve(options, results, pin=None):
    """Two-SAT reachability gives a witness or a contradiction, without enumerating combinations."""
    graph, reach, impossible = implications(options, results)
    for i in range(0, len(options), 2):
        if impossible[i] and impossible[i+1]:
            return Answer((), (), (_chain(graph, i), _chain(graph, i+1)))
    if pin is not None and impossible[pin]:
        return Answer((), (), (_chain(graph, pin),))
    fixed = reach[pin] if pin is not None else 0
    for i, blocked in enumerate(impossible):
        if blocked:
            fixed |= reach[i ^ 1]
    # Every implication also has its contrapositive, so an unforced question can take either side.
    chosen = fixed
    for i in range(0, len(options), 2):
        if not (chosen >> i) & 3:
            chosen |= reach[i]
    return Answer(tuple(i for i in range(len(options)) if (chosen >> i) & 1),
                  tuple(i for i in range(len(options)) if (fixed >> i) & 1), ())


def _checked(levels, plans, latest, context):
    """Never propagate an amount from one investigation over a held or different comparison."""
    rows = defaultdict(list)
    for ref, definitions in levels.items():
        for level, (link, pair) in definitions.items():
            observation = journal.observe(plans[ref], link, **context)
            previous = latest.get((ref, link.identity))
            value = None
            if observation and (not previous or _matches(observation, previous, link, context)):
                test = observation.test
                if (test.starts[-1] == link.start and test.sources[-1][0] == link.end
                        and not pair.assess(link, test)[1].startswith("Unknown")):
                    value = test.after, test.sources[-1][1]
            rows[level].append(value)
    return {level: items[0] for level, items in rows.items() if items[0] and len(set(items)) == 1}


def _name(i):
    return f"{i//2+1} · {_SIDES[i%2]}"


def _explain(st, answer, options, results, labels, *, source="Filed"):
    rows = []
    for chain in answer.conflicts:
        for a, b in pairwise(chain):
            if a == b ^ 1:
                level = next(k for k, (low, high) in options[a].items()
                             if k in results and not low <= results[k] <= high)
                other = f"{source} · {results[level]:,f}"
            else:
                level = next(k for k, (low, high) in options[a].items()
                             if k in options[b ^ 1] and (low > options[b ^ 1][k][1] or high < options[b ^ 1][k][0]))
                other = _name(b ^ 1) + " · " + _range(*options[b ^ 1][level])
            rows.append((_name(a), labels[level], _range(*options[a][level]), other, _name(b)))
    st.text("No combination fits." if len(answer.conflicts) == 2 else "This choice rules itself out.")
    st.caption("Each row shows a range conflict. Keeping the left choice forces the choice on the right. "
               "Follow the chain to see where it contradicts the starting choice.")
    fields = ("If I keep", "Figure", "Range", "Incompatible with", "Then I need")
    st.html(view._wrap(view._table("Why the explanations conflict", fields, rows)))


def render(st, plan, plans, latest, profile, context, prefix):
    levels = connected(plan, plans)
    if len(levels) < 3 or not st.checkbox("Can all linked investigations fit together?", key=prefix+"-network"):
        return
    ids = list(levels)
    scope = _scope(prefix, ids)
    labels = {k: f"{link.ticker} · {_label(link, pair.basis)}"
              for definitions in levels.values() for k, (link, pair) in definitions.items()}
    options = choices(levels)
    st.caption(f"{plan.links[0].start} to {plan.links[0].end} · Choose one side per investigation. "
               "Each shared figure must fit every chosen range, including endpoints. Only exact figures are "
               "linked. The calculation does not test causes or other relationships between figures.")
    rows = [(i+1, plans[ref].saved_at, plans[ref].event, plans[ref].question,
             ", ".join(labels[k] for k in levels[ref])) for i, ref in enumerate(ids)]
    st.html(view._wrap(view._table("Connected investigations",
                                  ("No.", "Saved", "Original", "Alternative", "Figures"), rows)))
    pin = st.selectbox("Keep one explanation fixed", range(len(options)), index=None, format_func=_name,
                       placeholder="Consider both sides of every question", key=scope+"-pin")
    verified = {}
    if st.checkbox("Require agreement with verified results so far", key=scope+"-filed"):
        verified = _checked(levels, plans, latest, context)
        st.caption(f"{len(verified)} of {len(labels)} figures verified. Unavailable or conflicting comparisons "
                   "do not constrain the ranges.")
        for k, (amount, url) in verified.items():
            st.link_button(f"{labels[k]} · Filed {amount:,f}", url, key=_scope(scope, k))
    results = {k: v for k, (v, _) in verified.items()}
    answer = solve(options, results, pin)
    if answer.conflicts:
        _explain(st, answer, options, results, labels)
    else:
        rows = []
        for node in answer.example:
            ref = ids[node//2]
            choice = (plans[ref].event, plans[ref].question)[node%2]
            possible = (_SIDES[node%2] + " only") if node in answer.forced else "Either"
            rows.append((node//2+1, possible, _SIDES[node%2], choice))
        st.html(view._wrap(view._table("One compatible combination",
                                      ("No.", "Possible sides", "Example", "Explanation"), rows)))
        rows = []
        for k, label in labels.items():
            bands = [options[node][k] for node in answer.example if k in options[node]]
            low, high = max(row[0] for row in bands), min(row[1] for row in bands)
            rows.append((label, len(bands), _range(low, high) if low != high else f"Only {low:,f}",
                         f"{results[k]:,f}" if k in results else "—"))
        st.html(view._wrap(view._table("Levels for this combination", ("Figure", "Ranges", "Shared level", "Filed"), rows)))
        st.caption("Either means each side can fit in some combination. They cannot necessarily be mixed freely. "
                   "The example tries original explanations first in save order. It assigns no likelihood or judgment.")
    selected = st.selectbox("Reopen a linked investigation", ids, format_func=lambda r: plans[r].event,
                            index=None, key=scope+"-reopen")
    if selected:
        st.button("Inspect the saved test", key=scope+"-open", on_click=st.session_state.update,
                  args=({"hp-portfolio-focus": (profile.revision, selected, None)},))
