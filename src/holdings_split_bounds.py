"""Exact shares of a fixed candidate weight that two holdings could supply together."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction


def _percent(value):
    with localcontext() as ctx:
        ctx.prec = 32
        number = Decimal(value.numerator) / value.denominator
        if (value * 100).denominator == 1:
            return f"{number:.2f}%"
        if number < Decimal("0.0001"):
            return "<0.0001%"
        if number > Decimal("99.9999"):
            return ">99.9999%"
        label = f"{number:.4f}"
        return ("" if Fraction(label) == value else "≈") + label + "%"


def _span(low, high):
    start, end = _percent(low), _percent(high)
    if low == high:
        return start
    if start == end:
        return f"Narrow range near {start}"
    return f"{start} to {end}"


@dataclass(frozen=True)
class Split:
    """Bounds on the first source in percentage points of the whole basket."""
    weight: Fraction
    low: Fraction
    high: Fraction
    reason: str

    @property
    def feasible(self):
        return self.low <= self.high

    @property
    def uses_both(self):
        return self.feasible and self.low < self.weight and self.high > 0

    @property
    def first_label(self):
        return _span(self.low, self.high) if self.feasible else "None"

    @property
    def second_label(self):
        return _span(self.weight - self.high, self.weight - self.low) if self.feasible else "None"


@dataclass(frozen=True)
class Bounds:
    possible: Split
    certain: Split
    sufficient: bool = True

    @property
    def outcome(self):
        if not self.sufficient:
            return "Insufficient weight"
        if not self.possible.feasible:
            return "No common split"
        if not self.certain.feasible:
            return "Depends on links"
        if (self.possible.low, self.possible.high) != (self.certain.low, self.certain.high):
            return "Some splits depend on links"
        return "Within limit"


def _solve(shares, first, second, weight, limits, cap, unknown):
    # x comes from the first holding. The second supplies weight - x.
    lower = [(Fraction(0), f"all from {second}"), (weight - shares[second], f"{second} capacity")]
    upper = [(weight, f"all from {first}"), (shares[first], f"{first} capacity")]
    fixed, blocked = [], []
    for present, in_first, in_second, proposed, name in limits:
        linked = unknown if proposed is None else proposed
        # Post-split exposure = intercept + x * (in_second - in_first).
        intercept = present + weight * (linked - in_second)
        if in_first and not in_second:
            lower.append((intercept - cap, name))
        elif in_second and not in_first:
            upper.append((cap - intercept, name))
        elif intercept > cap:
            blocked.append(name)
        elif intercept == cap:
            fixed.append(name)
    if blocked:
        return Split(weight, weight, Fraction(0), "Over limit for every split · " + ", ".join(blocked))
    low, high = max(v for v, _ in lower), min(v for v, _ in upper)
    minimum = ", ".join(name for v, name in lower if v == low)
    maximum = ", ".join(name for v, name in upper if v == high)
    reason = f"{first} minimum · {minimum}. {first} maximum · {maximum}."
    if low > high:
        reason = "Minimum exceeds maximum. " + reason
    elif fixed:
        reason += " At limit for every split · " + ", ".join(fixed)
    return Split(weight, low, high, reason)


def split_bounds(values, first, second, weight, groups, links, cap, names):
    """Unknown membership increases exposure monotonically. Solve the two extremes separately."""
    amounts = {k: Fraction(v) for k, v in values.items()}
    weight, cap = Fraction(weight), Fraction(cap)
    if (first == second or first not in amounts or second not in amounts or min(amounts.values()) <= 0
            or not 0 < weight <= 100 or not 0 <= cap <= 100):
        raise ValueError("Check the two holdings, stock values, candidate weight and exposure limit.")
    total = sum(amounts.values())
    shares = {k: 100 * v / total for k, v in amounts.items()}
    limits = []
    for group, proposed, name in zip(groups, links, names, strict=True):
        members = set(group)
        if (not members or not members <= shares.keys() or (proposed is not None and type(proposed) is not bool)
                or not isinstance(name, str) or not name.strip()):
            raise ValueError("Check the dependency, current holdings and candidate link.")
        present = sum(shares[k] for k in members)
        limits.append((present, first in members, second in members, proposed, name))
    if not limits:
        raise ValueError("Select a shared dependency.")
    if shares[first] + shares[second] < weight:
        empty = Split(weight, weight - shares[second], shares[first], "Insufficient weight")
        return Bounds(empty, empty, sufficient=False)
    args = shares, first, second, weight, limits, cap
    return Bounds(_solve(*args, False), _solve(*args, True))
