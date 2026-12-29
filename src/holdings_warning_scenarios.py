"""Bound simultaneous warnings with one consistent dollar outcome per pending company."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from itertools import pairwise, product

from src import holdings_expectations as forecasts, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_open_forecasts import _match
from src.holdings_scenarios import scenario_weight
from src.holdings_staggered_results import waiting_inventory
from src.holdings_thesis_filings import _SALES


@dataclass(frozen=True)
class Outcome:
    mask: int
    amount: Decimal | None
    triggered: bool | None


@dataclass(frozen=True)
class Scenario:
    choices: dict[str, Outcome]
    shared: int
    members: tuple[str, ...]
    size: Decimal | int


def choices(entry, thresholds, fixed):
    """One witness per distinct combination of directions and alert state, including strict equality."""
    if not entry:
        return (Outcome(fixed, None, None),)
    point = Decimal(entry.usd)
    low, high = Decimal(entry.low_usd or entry.usd), Decimal(entry.high_usd or entry.usd)
    edges = {low, high, *(level for _, level, _ in thresholds)}
    if entry.review_when:
        edges.add(Decimal(entry.review_usd))
    edges = sorted(v for v in edges if low <= v <= high)
    outcomes = {}
    with localcontext() as precision:
        precision.prec = 80
        for amount in [point, *edges, *((a + b)/2 for a, b in pairwise(edges))]:
            mask = fixed
            for bit, level, rising in thresholds:
                if (amount > level if rising else amount < level):
                    mask |= bit
            hit = entry.test_result(amount)
            outcomes.setdefault((mask, hit), Outcome(mask, amount, hit))
    return tuple(outcomes.values())


def _frontier(options, largest, quiet):
    # Adding a warning can only expand the covered set. Discard dominated masks per company.
    distinct = {}
    for option in options:
        if not quiet or not option.triggered:
            distinct.setdefault(option.mask, option)
    return tuple(o for k, o in distinct.items()
                 if not any(k != j and k & j == (k if largest else j) for j in distinct))


def extreme(by_company, values, *, largest, quiet):
    """Each test needs two distinct hits. An issuer in several shared tests contributes only once."""
    best = None
    groups = [_frontier(opts, largest, quiet) for opts in by_company.values()]
    with localcontext() as precision:
        precision.prec = 128
        for combo in product(*groups):
            seen = shared = 0
            for opt in combo:
                shared |= seen & opt.mask
                seen |= opt.mask
            names = tuple(n for n, opt in zip(by_company, combo, strict=True) if opt.mask & shared)
            size = sum((values[n] for n in names), Decimal(0)) if values else len(names)
            if best is None or (size > best.size if largest else size < best.size):
                best = Scenario(dict(zip(by_company, combo, strict=True)), shared, names, size)
    return best


def prepare(selected, observations, entries, context):
    bits = {ref: 1 << i for i, ref in enumerate(selected)}
    terms, fixed, locks, sources, gaps = {}, {}, {}, [], []
    for row in observations:
        link, bit = row.link, bits[row.ref]
        name = link.ticker
        terms.setdefault(name, [])
        if row.observation:
            if row.hit:
                fixed[name] = fixed.get(name, 0) | bit
            continue
        if row.state == "Recheck" or (
                link.end <= context["now"].date().isoformat() and not waiting_inventory(link, context)):
            gaps.append((name, link.test, link.end, "Recheck filing coverage or changed evidence"))
            continue
        match, issue = _match(selected[row.ref], link, entries, context, include_closed=True)
        if match:
            entry, prior = match
            baseline = prior.figures[entry.basis]
            if entry != locks.setdefault(name, entry):
                issue = "Choose one pending measure and quarter for this holding"
            elif entry.basis in _SALES and (Decimal(entry.low_usd or entry.usd) < 0 or baseline < 0):
                issue = "Need nonnegative revenue amounts"
            else:
                terms[name].append((bit, baseline, " rises " in link.test))
                sources.append((row, entry, prior, baseline))
                continue
        gaps.append((name, link.test, link.end, issue))
    if gaps:
        return {}, (), gaps
    return {n: choices(locks.get(n), t, fixed.get(n, 0)) for n, t in terms.items()}, sources, []


def render(st, root, selected, observations, context, values, token):
    try:
        entries, _ = forecasts.expectations(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify the private forecast history.")
        return
    options, sources, gaps = prepare(selected, observations, entries, context)
    if gaps:
        st.caption("Joint estimates need a comparable forecast for every pending test. Resolve these gaps or "
                   "narrow the selection above.")
        fields = ("Holding", "Test", "Quarter end", "Missing input")
        st.html(view._wrap(view._table("Unresolved forecast comparisons", fields, gaps)))
        return

    def exposure(scenario):
        return (scenario_weight(stock_exposure(values, scenario.members)[1]) if values
                else f"{len(scenario.members)} holdings")

    rows, examples = [], {}
    for label, quiet in (("All locked ranges", False), ("No pending rule fires", True)):
        minimum = extreme(options, values, largest=False, quiet=quiet)
        if not minimum:
            must = [n for n, opts in options.items() if all(o.triggered for o in opts)]
            st.caption("At least one rule fires throughout its entire range. Check " + ", ".join(must) + ".")
            continue
        maximum = extreme(options, values, largest=True, quiet=quiet)
        rows.append((label, exposure(minimum), exposure(maximum), ", ".join(maximum.members) or "None"))
        examples[label+" · Maximum"] = maximum
        examples[label+" · Minimum"] = minimum
    fields = ("Forecast condition", "Minimum", "Maximum", "One maximum example")
    st.html(view._wrap(view._table("Jointly possible shared warnings", fields, rows)))
    st.caption("Each holding uses one amount across its pending tests. Filed results stay fixed. All combinations "
               "of the locked ranges or points are allowed. Each example is possible under those assumptions. "
               "No probability, common cause or loss is inferred. A missing rule cannot flag any outcome.")
    labels = list(examples)
    chosen = st.selectbox("Inspect a consistent outcome", labels, index=2 if len(labels) > 2 else 0,
                          key=_scope(token, options, "examples"))
    example = examples[chosen]
    for i, (ref, plan) in enumerate(selected.items()):
        bit = 1 << i
        names = [n for n, outcome in example.choices.items() if outcome.mask & bit]
        state = "Multiple" if bit & example.shared else "Below two"
        st.text(f"{plan.event} · {state} · {', '.join(names) or 'None'}", width="stretch")
    amounts = []
    for row, entry, prior, level in sources:
        opt = example.choices[entry.ticker]
        result = {True: "Fires", False: "Quiet", None: "No rule"}[opt.triggered]
        amounts.append((entry.ticker, selected[row.ref].event, row.link.test, view.exact_usd(level),
                        entry.range_label or view.exact_usd(Decimal(entry.usd)), view.exact_usd(opt.amount), result))
    fields = ("Holding", "Saved test", "Warning if", "Earlier 10-Q", "Locked", "Example USD", "Dollar rule")
    st.html(view._wrap(view._table("Pending amounts in this example", fields, amounts)))
    with st.expander("Check the locked rules and earlier filings"):
        for row, entry, prior, _ in sources:
            st.text(f"{entry.ticker} · {row.link.role} · {entry.basis} · {entry.start} to {entry.end}\n"
                    f"Locked {entry.saved_at} · {entry.test_label() or 'No dollar rule'}", width="stretch")
            st.link_button(f"{entry.ticker} · 10-Q ended {prior.period.end}", prior.period.source_url,
                           key=_scope(token, row.ref, entry.ticker, "source"))
