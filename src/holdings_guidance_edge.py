"""Find sales that favor a locked estimate over the DCF mix and every point in original guidance."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from src import holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_forecast_offsets import _money
from src.holdings_scenarios import scenario_weight

OPEN = "Could my estimate beat both the model and the full guidance range?"
TITLE = "Reported sales that would favor my estimate"
EXPOSURE = "Would my rule catch every such result?"
STATES = ("Can stay quiet", "Always triggers", "No rule", "No strict win", "Unmeasured")


@dataclass(frozen=True)
class Band:
    low: int
    high: int | None

    @property
    def possible(self):
        return self.high is None or self.low <= self.high

    @property
    def description(self):
        if not self.possible:
            return "None"
        left = _money(Fraction(self.low, 100))
        if self.high is None:
            return "At least " + left
        right = _money(Fraction(self.high, 100))
        return right if self.low == self.high else left + " to " + right

    def quiet(self, entry):
        if not entry.review_when:
            return None
        limit = Fraction(entry.review_usd)*100
        if entry.review_when == "Below":
            return Band(max(self.low, ceil(limit)), self.high)
        upper = floor(limit)
        return Band(self.low, min(self.high, upper) if self.high is not None else upper)

    def status(self, entry):
        if not self.possible:
            return "No strict win"
        interval = self.quiet(entry)
        if interval is None:
            return "No rule"
        return "Can stay quiet" if interval.possible else "Always triggers"


def winning(mine, model, low, high):
    mine, model, low, high = map(Fraction, (mine, model, low, high))
    if low <= mine <= high or mine == model:
        return Band(1, 0)
    # Outside the range, beating the nearer boundary on my side implies beating all interior values.
    left, right = 0, None
    for reference in (model, low if mine < low else high):
        midpoint = (mine+reference)*50
        if mine > reference:
            left = max(left, floor(midpoint)+1)
        else:
            last = ceil(midpoint)-1
            right = last if right is None else min(right, last)
    return Band(left, right)


def realized(entry, model, guide, actual):
    """Score filed precision directly, independent of rounding in the illustrative cent grid."""
    mine, low, high, actual = map(Fraction, (entry.usd, guide.low, guide.high, actual))
    nearest = min(abs(actual-model), abs(actual-min(max(actual, low), high)))
    saved = nearest-abs(actual-mine)
    label = "Beat both" if saved > 0 else "Tied nearest" if not saved else "Did not beat both"
    rule = {True: "Triggered", False: "Quiet", None: "No rule"}[entry.test_result(actual)]
    return label, _money(saved, True), rule


def eligible(observations, sets, reporting):
    scopes = {}
    for name, members in sets.items():
        if reporting is not None:
            from src.holdings_reporting_window import classify
            unknown = classify(members, reporting)["Unscored"]
            scopes[name] = {k for k in members if k[0] not in unknown}
        else:
            scopes[name] = {k for k, stamp in members.items() if k in observations
                            and (not stamp or stamp < _utc_timestamp(observations[k][0].saved_at))}
    return scopes


def render(st, root, observations, sets, values, token, *, reporting=None):
    if not observations or not st.checkbox(OPEN, key=token+"-guidance-edge"):
        return
    try:
        records, _ = guidance.saved_guidance(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Check the private guidance history. The forecast and DCF comparison remains available.")
        return
    scopes = eligible(observations, sets, reporting)
    included = set().union(*scopes.values())
    if not included:
        st.caption("No forecast meets the timing and evidence checks in the selected groups.")
        return
    plans, rows, missing = {}, [], []
    for key, (entry, model, actual) in observations.items():
        if key not in included:
            continue
        guide = guidance._at_lock(records, entry)
        if not guide or guide.withdrawn:
            missing.append((key[0], "Withdrawn at lock" if guide else "No matching range recorded before lock"))
            continue
        band = winning(entry.usd, model, guide.low, guide.high)
        quiet = band.quiet(entry)
        plans[key] = entry, guide, band
        result = realized(entry, model, guide, actual) if actual is not None else ("No result", "—", "—")
        rows.append((key[0], _money(entry.usd), _money(model), guide.interval, band.description,
                     quiet.description if quiet else "No rule", *result))
    if missing:
        st.html(view._wrap(view._table("Guidance comparison withheld", ("Stock", "Reason"), missing)))
    if not plans:
        return
    headers = ("Stock", "Mine", "Model", "Guidance at lock", "Strict win", "Win without trigger",
               "Filed result", "Error saved", "Filed rule")
    st.html(view._wrap(view._table(TITLE, headers, rows)))
    st.caption("The strict win interval excludes ties and assumes nonnegative sales in whole cents. If your point "
               "falls inside guidance it can never beat every value in that range. Error saved uses the actual "
               "reported amount and the closest alternative, including any point inside guidance. This is a "
               "sensitivity check. The closest point is calculated from the recorded bounds.")

    def describe(names):
        if not names:
            return "—"
        return ", ".join(sorted(names)) + (" · "+scenario_weight(stock_exposure(values, names)[1]) if values else "")

    groups = []
    for label, members in sets.items():
        columns = {k: [] for k in STATES}
        for key in members:
            status = "Unmeasured"
            if key in plans and key in scopes[label]:
                entry, _, band = plans[key]
                status = band.status(entry)
            columns[status].append(key[0])
        groups.append((label, *(describe(columns[k]) for k in STATES)))
    st.html(view._wrap(view._table(EXPOSURE, ("Scope", *STATES), groups)))
    st.caption("Rule coverage concerns possible sales amounts even after a result arrives. Weights use the whole "
               "stock portfolio. A missing rule is separate from a rule that stays quiet.")
    with st.expander("Check the rules and original guidance"):
        for key, (entry, guide, _) in plans.items():
            st.text(f"{key[0]} · Locked {entry.saved_at} · {entry.test_label() or 'No rule'}\n"
                    f"Published {guide.published} · Recorded {guide.saved_at}\n{guide.wording}", width="stretch")
            st.link_button(key[0]+" · Guidance source", guide.source, key=_scope(token, key, guide))
