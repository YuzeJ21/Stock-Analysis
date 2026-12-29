"""Can one change in demand cover the linked businesses' earnings and spending needs?"""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil, floor

from src import holdings_review as view
from src.holdings_portfolio_valuation import _multiple
from src.holdings_scenarios import scenario_dollars


def _rate(tick):
    return f"{Decimal(tick) / 100:,.2f}%"


@dataclass(frozen=True)
class Requirement:
    name: str
    gap: Fraction
    per_tick: Fraction

    def remaining(self, tick):
        return self.gap - self.per_tick * tick


@dataclass(frozen=True)
class Band:
    low: int
    high: int | None
    left: str
    right: str
    fixed: tuple

    @property
    def possible(self):
        return not self.fixed and (self.high is None or self.low <= self.high)

    @property
    def label(self):
        if not self.possible:
            return "None"
        if self.high is None:
            return "At least " + _rate(self.low)
        if self.low == self.high:
            return _rate(self.low)
        return f"{_rate(self.low)} to {_rate(self.high)}"


def constraints(paths, changes, assumptions, both):
    """One tick is a 0.01 percentage point change in demand. Use the same companies on both sides."""
    earnings, cash = [], []
    minimum = -10000
    for key, shock in changes.items():
        name = key[0]
        if name not in assumptions:
            continue
        start = paths[name][0]
        sales = Fraction(start.sales)
        rate, budget = (Fraction(str(x)) for x in assumptions[name])
        share, flow = Fraction(str(shock.exposed)), Fraction(str(shock.flow))
        if share == 100:
            minimum = -9999  # Total sales must remain positive.
        exposed = sales * share / 100
        case = (max if both else min)(start.cases, key=lambda c: c[3])
        with localcontext() as ctx:
            ctx.prec = 40  # Remove guard digits from the inverse calculation, as in the individual hurdle.
            target = Fraction(+case[3])
        earnings.append(Requirement(f"{name} earnings at {_multiple(case[0])}", target-sales*Fraction(start.margin)/100,
                                    exposed * flow / 1_000_000))
        cash.append(Requirement(f"{name} spending", budget - sales*rate/100, exposed * rate / 1_000_000))
    return minimum, earnings, cash


def solve(minimum, requirements):
    low, high, left, right = minimum, None, "Demand floor", "—"
    fixed = []
    for r in requirements:
        if not r.per_tick:
            if r.gap > 0:
                fixed.append(r.name)
            continue
        boundary = r.gap / r.per_tick
        if r.per_tick > 0 and ceil(boundary) > low:
            low, left = ceil(boundary), r.name
        if r.per_tick < 0 and (high is None or floor(boundary) < high):
            high, right = floor(boundary), r.name
    return Band(low, high, left, right, tuple(fixed))


def conflicts(minimum, requirements):
    """Hold every other condition fixed. Find the smallest residual gap for the omitted one."""
    for i, r in enumerate(requirements):
        rest = solve(minimum, requirements[:i] + requirements[i+1:])
        if not rest.possible:
            continue
        tick = rest.high if r.per_tick > 0 else rest.low
        if tick is not None and r.remaining(tick) > 0:
            yield r.name, rest, tick, r.remaining(tick)


def render_limits(st, version, paths, changes, assumptions):
    if len(assumptions) < 2 or not st.checkbox("Can one demand change satisfy all modeled companies?",
                                             key=version+"-joint-demand"):
        return
    st.caption("Only companies with both demand and cash assumptions enter this check. "
               "It applies one total change from plan at each company's own exit, keeping earnings per changed "
               "sales dollar and operating cash margin fixed. Missing companies remain unknown.")
    rows, details = [], []
    for both, label in ((False, "At least one P/E"), (True, "Both P/Es")):
        minimum, earnings, cash = constraints(paths, changes, assumptions, both)
        eps = solve(minimum, earnings)
        joint = solve(minimum, earnings+cash)
        left = f"{joint.left} · {_rate(joint.low)}"
        right = f"{joint.right} · {_rate(joint.high)}" if joint.high is not None else "—"
        rows.append((label, eps.label, joint.label, left, right, ", ".join(joint.fixed) or "—"))
        if joint.possible:
            continue
        for name, other, tick, gap in conflicts(minimum, earnings+cash):
            with localcontext() as ctx:
                ctx.prec = 60
                amount = Decimal(gap.numerator) / gap.denominator
            details.append((label, name, other.label, _rate(tick), scenario_dollars(amount)))
        if not any(row[0] == label for row in details):
            st.caption(f"{label} · Removing any one requirement still leaves a conflict.")
    fields = ("EPS test", "Earnings only", "With spending", "Minimum from", "Maximum from", "Fixed shortfall")
    st.html(view._wrap(view._table("Common demand changes that meet exit requirements", fields, rows)))
    st.caption("The range includes both ends in 0.01 percentage point steps. Each EPS requirement uses the "
               "target itself. A fixed shortfall cannot be closed by changing demand. The bounds show the "
               "first requirement at each extreme. These are mathematical conditions, not forecasts.")
    if details:
        fields = ("EPS test", "Requirement set aside", "Range for all others", "Best change for gap", "Gap ($M)")
        st.html(view._wrap(view._table("Which requirement conflicts with the others?", fields, details)))
        st.caption("Each row sets aside one requirement and shows its smallest remaining shortfall in USD millions "
                   "while all others hold. The gap is in total earnings or operating cash. For a fixed gap, "
                   "the lowest feasible demand change is shown.")
