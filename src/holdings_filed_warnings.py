"""Bring coincident filed warnings to Daily without waiting for the owner's review date."""
from dataclasses import dataclass

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_rule_outcomes import evaluate
from src.holdings_scenarios import scenario_weight


@dataclass(frozen=True)
class Signal:
    ref: str
    saved: str
    end: str
    members: tuple
    focus: tuple
    challenges: tuple
    misses: tuple
    quiet: tuple
    unruled: tuple
    evidence: str

    @property
    def label(self):
        return f"{', '.join(key[0] for key in self.members)} · Saved {self.saved[:19]} UTC"

    @property
    def reason(self):
        clues = []
        for label, names in (("Business warnings", self.challenges), ("Outside range", self.misses),
                             ("Quiet rule", self.quiet), ("No dollar rule", self.unruled)):
            if names:
                clues.append(label+" · "+", ".join(names))
        return " / ".join(clues)

    def route(self, revision):
        return {"hp-section": "Business review", "hp-portfolio-focus": (revision, self.ref, self.focus, self)}


def signal(plan, readings, locks):
    """Require two distinct companies within the same plan and overlapping quarters, even for mixed deadlines."""
    cutoff = min(link.end for link in plan.links)
    if len(plan.links) < 2 or max(link.start for link in plan.links) > cutoff:
        return
    verified = {}
    for link in plan.links:
        observation, previous = readings.get(link.ticker, (None, None))
        if not observation or previous and previous.evidence != observation.evidence:
            continue
        result, _ = evaluate(link, observation, locks)
        if (not result or not journal.matches_prediction(plan, link.identity, result.entry.basis)
                or _utc_timestamp(result.entry.saved_at).date().isoformat() >= cutoff):
            continue
        if isinstance(plan, journal.RangeInvestigation):
            trial = plan.predictions[plan.identities.index(link.identity)]
            if trial.assess(link, observation.test)[1].startswith("Unknown"):
                continue
        verified[link.ticker] = link, observation, result, previous

    warnings, outside, quiet, unruled = [], [], [], []
    for name, (_, observation, result, _) in verified.items():
        if result.challenge:
            warnings.append(name)
            if result.trigger is False:
                quiet.append(name)
            elif result.trigger is None:
                unruled.append(name)
        if result.entry.low_usd and result.entry.range_distance(observation.test.after):
            outside.append(name)
    if len(warnings) < 2 or not (quiet or unruled):
        warnings, quiet, unruled = [], [], []
    if len(outside) < 2:
        outside = []
    names = tuple(dict.fromkeys((*quiet, *outside, *unruled, *warnings)))
    open_names = [name for name in names if not verified[name][3]]
    if not open_names:
        return
    members = tuple(verified[n][0].identity for n in names)
    dates = sorted({verified[n][0].end for n in names})
    evidence = tuple((n, verified[n][1].evidence, verified[n][2].entry) for n in names)
    return Signal(journal.reference(plan), _utc_timestamp(plan.saved_at).isoformat(), " / ".join(dates),
                  members, verified[open_names[0]][0].identity,
                  tuple(warnings), tuple(outside), tuple(quiet), tuple(unruled), _scope("coincident", evidence))


def render(st, profile, items, values, day):
    names = {key[0] for cue in items for key in cue.members}
    text = f"{len(names)} holdings across {len(items)} open tests"
    if values and names <= values.keys():
        text += f" · {scenario_weight(stock_exposure(values, names)[1])} of stock value at {day} closes"
    st.text("Linked results to investigate · " + text, width="stretch")
    st.caption("Two or more companies missed their ranges or triggered business warnings with at least one "
               "quiet or absent dollar rule. Holdings count once across tests, including reviewed companions. "
               "These results can have different causes. Missing comparisons are excluded.")
    rows = [(cue.label, cue.end, cue.reason) for cue in items]
    st.html(view._wrap(view._table("Linked forecast results", ("Saved test", "Quarter ends", "Findings"), rows)))
    chosen = st.selectbox("Investigate linked results", range(len(items)), key=_scope(profile.revision, items),
                          format_func=lambda i: f"{i+1} · {items[i].label} · {items[i].end}")
    cue = items[chosen]
    st.button(f"Review linked results for {cue.focus[0]}", key=_scope("linked-review", cue.ref, cue.evidence),
              on_click=st.session_state.update, args=(cue.route(profile.revision),))
