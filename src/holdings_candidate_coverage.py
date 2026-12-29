"""What sets of business criteria could a candidate meet across the owner's actual stock basket?"""
from dataclasses import dataclass
from decimal import localcontext
from fractions import Fraction

from src import holdings_review as view
from src.holdings_analytics import analyze_holdings, checked_session_prices
from src.holdings_business_history import _scope
from src.holdings_candidate_changes import _score
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_scenarios import _hold, scenario_weight


@dataclass(frozen=True)
class Evidence:
    worst: tuple
    ends: tuple
    status: str
    observed: tuple = ()


def summarize(pairs, criteria, n):
    """An observed failure counts even if a different measure is missing."""
    sample = pairs[:n]
    columns = []
    with localcontext() as ctx:
        ctx.prec = 330
        for name, (_, floor) in criteria.compare(None).items():
            gaps = [(criteria.compare(pair)[name][0], pair[0].end) for pair in sample]
            actual = [value for value, _ in gaps if value is not None]
            low = min(actual, default=None)
            dates = tuple(day for value, day in gaps if value == low and low is not None)
            columns.append((low if len(actual) == n else None, dates, low, low is not None and low < floor))
    worst, dates, observed, missed = zip(*columns, strict=True)
    status = "Below" if any(missed) else "Unknown" if None in worst else "Meets"
    return Evidence(worst, dates, status, observed)


def frontier(evidence, floors, fixed, mass, target):
    """Every feasible minimum can be tightened to the component-wise floor of a qualifying subset."""
    rows = {k: item.worst for k, item in evidence.items() if None not in item.worst
            and all(item.worst[i] >= floors[i] for i in fixed)}
    if sum(mass[k] for k in rows) < target:
        return []
    free = tuple(i for i in range(len(floors)) if i not in fixed)
    if not free:
        return [(floors, tuple(rows))]
    points = {key: tuple(values[i] for i in free) for key, values in rows.items()}
    corners = set()
    for point in points.values():
        corners.update(tuple(map(min, previous, point)) for previous in tuple(corners))
        corners.add(point)

    def covers(a, b):
        return all(x >= y for x, y in zip(a, b, strict=True))

    # Lexicographically descending order places every possible dominator first.
    solutions = []
    for point in sorted(corners, reverse=True):
        if any(covers(better, point) for better, _ in solutions):
            continue
        names = tuple(k for k, values in points.items() if covers(values, point))
        if sum(mass[k] for k in names) >= target:
            solutions.append((point, names))
    result = []
    for point, names in solutions:
        limits = list(floors)
        for i, value in zip(free, point, strict=True):
            limits[i] = value
        result.append((tuple(limits), names))
    return result


def _weights(profile, checks, now):
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if _hold(result):
        return None, None
    for position in profile.positions:
        _, issue = checked_session_prices(position, checks.get(position.identity), profile.as_of, now)
        if issue:
            return None, None
    return stock_values(result["positions"]), result["as_of"]


def _pct(number):
    return view.pct(number, unit=" pp") if number is not None else "—"


def replay(pairs, criteria):
    """Keep matching periods for both facts, then hold each side at its earlier level in turn."""
    if len(pairs) < 2:
        return None
    current, earlier = pairs[:2]
    candidate_only = current[0], earlier[1]
    holding_only = earlier[0], current[1]
    states = tuple(_score(criteria, pair) for pair in (earlier, candidate_only, holding_only, current))
    drivers = []
    if states[-1] == "Meets":
        for pair, issuer in ((candidate_only, "Holding weakened"), (holding_only, "Candidate improved")):
            for name, (gap, floor) in criteria.compare(pair).items():
                if gap is not None and gap < floor:
                    drivers.append((issuer, name, gap, floor))
    return states, drivers


def _explain(st, histories, criteria, coverage):
    rows, reasons, weaker, independent, unknown = [], [], set(), set(), set()
    for name, pairs in histories.items():
        result = replay(pairs, criteria)
        if result is None:
            if pairs and _score(criteria, pairs[0]) == "Meets":
                unknown.add(name)
            continue
        states, drivers = result
        if states[-1] == "Meets":
            {"Below": weaker, "Meets": independent, "Unknown": unknown}[states[1]].add(name)
        rows.append((name, pairs[1][0].end, pairs[0][0].end, *states))
        for cause, metric, trial, floor in drivers:
            actual = criteria.compare(pairs[0])[metric][0]
            reasons.append((name, cause, metric, _pct(floor), _pct(trial), _pct(actual)))
    if not rows:
        st.caption("Two consecutive matched periods are required to separate the changes.")
        return
    st.text(f"Of the latest passes, measured across all holdings\nDepends on a weaker holding · {coverage(weaker)}"
            f"\nStill passes against the prior holding · {coverage(independent)}"
            f"\nMissing earlier comparison · {coverage(unknown)}", width="stretch")
    fields = ("Holding", "Earlier end", "Latest end", "Earlier", "Only candidate changed",
              "Only holding changed", "Latest")
    st.html(view._wrap(view._table("Which company changed the comparison?", fields, rows)))
    st.caption("The two middle tests freeze one company’s measures at their previous levels. These are "
               "hypothetical gaps using today's criteria. A pass may require changes in both companies.")
    if reasons:
        fields = ("Holding", "Necessary change", "Measure", "Minimum", "Without change", "Latest gap")
        st.html(view._wrap(view._table("Changes needed for the latest pass", fields, reasons)))


def render(st, pairs, criteria, profile, checks, now, key):
    if not st.checkbox("Which minimums could hold across my portfolio?", key=key+"-breadth"):
        return
    names = tuple(p.ticker for p in profile.positions)
    histories = {other[0]: group for (_, other), group in pairs.items()}
    values, day = _weights(profile, checks, now)
    metrics = tuple(criteria.compare(None))
    minimums = tuple(minimum for _, minimum in criteria.compare(None).values())
    token = _scope(key, pairs, values, day, metrics, minimums, profile.revision)

    def coverage(stocks):
        return scenario_weight(stock_exposure(values, stocks)[1]) if values else str(len(stocks))

    rows, records = [], {}
    for n in range(1, 4):
        evidence = records[n] = {name: summarize(histories.get(name, ()), criteria, n) for name in names}
        groups = {label: {k for k, row in evidence.items() if row.status == label}
                  for label in ("Meets", "Below", "Unknown")}
        rows.append((str(n), ", ".join(sorted(groups["Meets"])) or "None", coverage(groups["Meets"]),
                     coverage(groups["Below"]), coverage(groups["Unknown"]),
                     coverage(groups["Meets"] | groups["Unknown"])))
    st.html(view._wrap(view._table("Coverage of my business criteria",
                                  ("Periods", "Meets against", "Meets", "Below", "Unknown", "Most possible"), rows)))
    if values:
        st.caption(f"Stock weights at {day} closes use all holdings, including missing comparisons.")
    else:
        st.caption("Using counts of holdings. Current, comparable stock weights are unavailable.")
    st.caption("Each minimum must hold in every period, starting with the latest. One observed miss fails the "
               "test. Most possible includes every unknown. These are business comparisons at today’s weights "
               "or counts, separate from valuation, dependencies and investment returns.")
    if st.checkbox("Does the candidate pass because holdings weakened?", key=token+"-explain"):
        _explain(st, histories, criteria, coverage)
    periods = st.selectbox("Consecutive periods required", (1, 2, 3), key=token+"-periods")
    evidence = records[periods]
    rows = [(name, item.status, *(_pct(v) if v is not None else _pct(known)+" (partial)" if known is not None
                                 else "—" for v, known in zip(item.worst, item.observed, strict=True)))
            for name, item in evidence.items()]
    st.html(view._wrap(view._table("Smallest verified gaps across required periods",
                                  ("Holding", "Current test", *metrics), rows)))
    st.caption("Candidate minus holding in percentage points. Partial values cover only available periods. "
               "Only complete comparisons can establish a set of minimums below.")
    misses = [(name, metric, _pct(low), _pct(limit), ", ".join(ends))
              for name, item in evidence.items() for metric, low, limit, ends in
              zip(metrics, item.observed, minimums, item.ends, strict=True) if low is not None and low < limit]
    if misses:
        fields = ("Holding", "Measure", "Lowest observed gap", "Minimum", "Period end")
        st.html(view._wrap(view._table("Verified misses against my criteria", fields, misses)))
    if not any(None not in item.worst for item in evidence.values()):
        return
    weighted = bool(values and st.checkbox("Set the target by stock weight", key=token+"-weight"))
    if weighted:
        raw = st.number_input("Cover at least this share of stock value (%)", 0.01, 100., value=None,
                              key=token+"-min-weight")
        if raw is None:
            return
        mass = {name: Fraction(value) for name, value in values.items()}
        target = sum(mass.values()) * Fraction(str(raw)) / 100
    else:
        target = st.selectbox("Meet criteria against at least this many holdings", range(1, len(names)+1),
                              key=token+"-min-count")
        mass = dict.fromkeys(names, 1)
    locked = st.multiselect("Keep these minimums fixed", metrics, key=token+"-fixed") if len(metrics) > 1 else ()
    fixed = {metrics.index(name) for name in locked}
    solutions = frontier(evidence, minimums, fixed, mass, target)
    if not solutions:
        st.caption("The complete comparisons cannot reach this target with the selected minimums fixed.")
        return
    options = [(str(i), ", ".join(group), coverage(group), *(_pct(v) for v in values_))
               for i, (values_, group) in enumerate(solutions, 1)]
    st.html(view._wrap(view._table("Business thresholds that reach this target",
                                  ("Set", "Meets against", "Weight" if values else "Count", *metrics), options)))
    st.caption("Each row is a separate combination. Raising any adjustable minimum further would require "
               "loosening another or missing the target. Only verified periods enter this calculation. "
               "No filter is saved or applied.")
    selected = st.selectbox("Inspect a threshold set", range(1, len(solutions)+1),
                            key=_scope(token, periods, target, fixed, weighted))
    trial, group = solutions[selected-1]
    detail = []
    with localcontext() as ctx:
        ctx.prec = 330
        for i, metric in enumerate(metrics):
            limits = [f"{name} · {', '.join(evidence[name].ends[i])}" for name in group
                      if evidence[name].worst[i] == trial[i]]
            detail.append((metric, _pct(minimums[i]), _pct(trial[i]), _pct(trial[i]-minimums[i]),
                           "Fixed" if i in fixed else " / ".join(limits)))
    st.html(view._wrap(view._table("Which filing limits each threshold?",
                                  ("Measure", "My minimum", "Tested", "Difference", "Holding and end"), detail)))
    st.caption("Inspect the source of a business gap below to check the underlying reports for each holding.")
