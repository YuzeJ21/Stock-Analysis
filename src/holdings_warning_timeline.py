"""Trace when overlapping, precommitted operating tests began to challenge multiple holdings."""
from dataclasses import dataclass
from itertools import groupby

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices


@dataclass(frozen=True)
class Reading:
    ref: str
    link: journal.Link
    observation: journal.Observation | None
    accepted: object
    state: str

    @property
    def hit(self):
        return self.observation is not None and self.observation.test.direction == "Same direction"


def collect(selected, latest, context):
    for ref, plan in selected.items():
        for i, link in enumerate(plan.links):
            obs = journal.observe(plan, link, **context)
            if obs and isinstance(plan, journal.RangeInvestigation):
                if plan.predictions[i].assess(link, obs.test)[1].startswith("Unknown"):
                    obs = None
            previous = latest.get((ref, link.identity))
            accepted = None
            if obs:
                anchor = original_period_filing(context["inventories"][link.identity], link.end)
                accepted = _utc_timestamp(anchor["accepted_at"])
                state = ("Reviewed" if previous.evidence == obs.evidence else "Changed") if previous else "Open"
            else:
                state = "Recheck" if previous else "Unverified"
            yield Reading(ref, link, obs, accepted, state)


def combine(rows, *, include_unknown=False):
    """Count only holdings inside one test that has at least two different issuers meeting its conditions."""
    groups = {}
    for row in rows:
        if row.hit or (include_unknown and not row.observation):
            groups.setdefault(row.ref, set()).add(row.link.ticker)
    return {ref: names for ref, names in groups.items() if len(names) >= 2}


def _union(groups):
    return set().union(*groups.values())


def sequence(rows):
    """Events at exactly the same acceptance time enter together."""
    known = sorted((r for r in rows if r.accepted), key=lambda r: r.accepted)
    seen, linked = {}, set()
    for stamp, batch in groupby(known, key=lambda r: r.accepted):
        additions, joined = set(), set()
        for row in batch:
            additions.add(row.link.ticker)
            if row.hit:
                names = seen.setdefault(row.ref, set())
                names.add(row.link.ticker)
                if len(names) > 1:
                    joined.update(names)
        before = linked.copy()
        linked.update(joined)
        yield stamp, additions, linked-before, linked.copy()


def _names(names):
    return ", ".join(sorted(set(names))) or "—"


def _window(plans):
    periods = [(link.start, link.end) for plan in plans for link in plan.links]
    return max(start for start, _ in periods), min(end for _, end in periods)


def render(st, root, plans, latest, context, profile, scope):
    available = {ref: p for ref, p in reversed(plans.items()) if len(p.links) >= 2}
    if not available or not st.checkbox("When did more than one holding trigger the same business test?",
                                        key=scope+"-timeline"):
        return

    def describe(ref):
        plan = available[ref]
        return f"{plan.event} · {_names(k[0] for k in plan.identities)} · Saved {plan.saved_at}"

    st.caption("Choose saved tests whose quarters overlap. A warning means a company moved in the direction "
               "you set as a challenge. Each company retains its own role, measure and fiscal dates.")
    refs = st.multiselect("Business tests to trace in filing order", list(available), format_func=describe,
                          key=_scope(scope, tuple(available), "warning-tests"))
    if not refs:
        return
    selected = {ref: available[ref] for ref in refs}
    start, end = _window(selected.values())
    if start > end:
        st.caption("These tests have no fiscal dates in common. Choose an overlapping reporting cycle.")
        return
    observations = tuple(collect(selected, latest, context))
    values, day = _prices(profile, context["checks"], context["now"])

    def size(names):
        return scenario_weight(stock_exposure(values, names)[1]) if values else str(len(names))

    st.caption(f"Common dates · {start} to {end}. " +
               (f"All weights use current holdings at the {day} closes, even for earlier filings." if values
                else "No comparable prices. Showing numbers of holdings."))
    lower = _union(combine(observations))
    upper = _union(combine(observations, include_unknown=True))
    unit = "Weight" if values else "Count"
    st.text(f"At least two warnings in one test · {size(lower)} · {_names(lower)}\n"
            f"Including possible warnings · {size(upper)} · Additional holdings · {_names(upper-lower)}",
            width="stretch")
    st.caption("A holding enters the total when a second company triggers the same saved test. Overlapping "
               "tests count each stock once. The upper bound treats every unresolved condition as triggered, "
               "even if some cannot occur together. A common cause remains unproven.")
    summary = []
    for ref, plan in selected.items():
        members = [r for r in observations if r.ref == ref]
        met = {r.link.ticker for r in members if r.hit}
        missing = {r.link.ticker for r in members if not r.observation}
        other = {r.link.ticker for r in members if r.observation and not r.hit}
        state = "Multiple" if len(met) > 1 else "Possible" if len(met | missing) > 1 else "Below two"
        summary.append((plan.event, _names(met), _names(other), _names(missing), state))
    fields = ("Saved test", "Challenged", "Opposite or flat", "Unverified", "Warnings")
    st.html(view._wrap(view._table("Operating warnings across business tests", fields, summary)))
    history = [(stamp.isoformat(), _names(names), _names(new), _names(all_names), size(all_names))
               for stamp, names, new, all_names in sequence(observations)]
    if history:
        fields = ("Accepted UTC", "Filed", "Newly counted", "Cumulative", unit)
        st.html(view._wrap(view._table("When warnings extended to other holdings", fields, history)))
        st.caption("Simultaneous filings enter together. This reconstruction uses originals that still verify. "
                   "It cannot establish when you read them or recreate removed evidence.")
    options = {i: row for i, row in enumerate(observations)}

    def label(i):
        row = options[i]
        return f"{i+1} · {row.link.ticker} · {selected[row.ref].event} · {row.link.end}"

    token = _scope(scope, observations, values, day)
    if any(not row.observation for row in observations) and st.checkbox(
            "Which shared warnings could my dollar rules miss?", key=token+"-quiet"):
        from src.holdings_warning_scenarios import render as assess
        assess(st, root, selected, observations, context, values, token)

    index = st.selectbox("Check a warning or counterexample", list(options), format_func=label, key=token+"-inspect")
    chosen = options[index]
    link = chosen.link
    st.text(f"{link.ticker} · {link.role} · {link.start} to {link.end}\n"
            f"My challenge · {link.test} · {chosen.state}", width="stretch")
    if chosen.observation:
        st.text(chosen.observation.reading, width="stretch")
        for closing, url in chosen.observation.test.sources:
            st.link_button(f"{link.ticker} · Verify 10-Q ending {closing}", url, key=_scope(token, index, closing))
    else:
        st.caption("Check both original filings, reporting dates and definitions. No warning is assigned.")
    if st.button("Open this company’s original test", key=_scope(token, index, "original")):
        st.session_state["hp-portfolio-focus"] = (profile.revision, chosen.ref, link.identity)
        st.rerun()
