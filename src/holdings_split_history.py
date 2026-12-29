"""Two-source concentration, anchored to the last close and revalued at fixed quantities."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.holdings_replacement_history import _weight, matched_prices
from src.holdings_split_bounds import Split


@dataclass(frozen=True)
class Exposure:
    day: str
    group: int
    assumed: bool
    before: Fraction
    linked: Fraction
    linked_change: Fraction
    total: Fraction
    total_change: Fraction

    def value(self, x):
        return 100 * (self.linked + x * self.linked_change) / (self.total + x * self.total_change)


def paths(dates, prices, baskets, first, second, weight, groups, links):
    """x percentage points supplied by the first source, weight - x by the second."""
    unit = sum(map(Fraction, baskets[-1].values())) / 100
    weight = Fraction(weight)
    if (len(dates) != 22 or sorted(set(dates)) != list(dates) or min(prices) <= 0 or first == second
            or not 0 < weight <= 100 or weight * unit > Fraction(baskets[-1][first]) + Fraction(baskets[-1][second])):
        raise ValueError("Check matched dates, allocation and source capacity.")
    rows = []
    for date, price, basket in zip(dates, prices, baskets, strict=True):
        if basket.keys() != baskets[-1].keys() or min(basket.values()) <= 0:
            raise ValueError("Check the stock values at each close.")
        values = {key: Fraction(v) for key, v in basket.items()}
        a = unit * values[first] / Fraction(baskets[-1][first])
        b = unit * values[second] / Fraction(baskets[-1][second])
        added = unit * weight * Fraction(price) / Fraction(prices[-1])
        total = sum(values.values())
        for i, (group, link) in enumerate(zip(groups, links, strict=True)):
            linked = sum(values[k] for k in set(group))
            for assumed in ((False, True) if link is None else (link,)):
                rows.append(Exposure(date, i, assumed, 100 * linked / total,
                                     linked + added * assumed - weight * b * (second in group),
                                     b * (second in group) - a * (first in group),
                                     total + added - weight * b, b - a))
    return rows


def common(rows, span, cap, links, assume, names, first):
    """Intersect the last-close bounds with the exact linear constraint for each earlier close."""
    if not span.feasible:
        return span
    low, high = span.low, span.high
    cap = Fraction(cap)
    lower = upper = "Latest close or capacity"
    for row in rows:
        if links[row.group] is None and row.assumed != assume:
            continue
        # The denominator stays positive inside the capacity bounds.
        gap = 100 * row.linked - cap * row.total
        slope = 100 * row.linked_change - cap * row.total_change
        label = f"{row.day} · {names[row.group]}"
        if not slope:
            if gap > 0:
                return Split(span.weight, span.weight, Fraction(0), "Every split exceeds the limit · " + label)
        elif slope > 0 and -gap / slope < high:
            high, upper = -gap / slope, label
        elif slope < 0 and -gap / slope > low:
            low, lower = -gap / slope, label
    reason = f"{first} minimum · {lower}. {first} maximum · {upper}."
    if low > high:
        reason = "No overlap. " + reason
    return Split(span.weight, low, high, reason)


def render_ranges(st, context, values, first, second, bounds, groups, links, cap, names, key):
    if not st.checkbox("Would the same split meet the limits across 22 closes?", key=key+"-history"):
        return
    match = matched_prices(st, *context, values)
    if not match:
        return
    weight = bounds.possible.weight
    rows = paths(*match, first, second, weight, groups, links)
    st.caption(f"Use the {rows[-1].day} close to set quantities. Revalue the same hypothetical shares back to "
               f"{rows[0].day} with current business links and a changing total stock value. "
               "This is a sensitivity check. No daily rebalancing or actual transaction history is assumed.")
    display = []
    for assume in ((False, True) if None in links else (False,)):
        label = ("Linked" if assume else "Unlinked") if None in links else "As entered"
        last = bounds.certain if assume else bounds.possible
        span = common(rows, last, cap, links, assume, names, first)
        display.append((label, last.first_label, span.first_label, span.second_label, span.reason))
    fields = ("Unknown links", f"{first} last close", f"{first} all closes", f"{second} all closes", "What binds")
    st.html(view._wrap(view._table("Common split across 22 closes", fields, display)))
    return rows


def render_split(st, rows, x, cap, names):
    grouped = {}
    for row in rows:
        grouped.setdefault((row.group, row.assumed), []).append((row.day, row.before, row.value(Fraction(x))))
    table = []
    for (i, linked), series in grouped.items():
        over = [day for day, _, after in series if after > cap]
        new = sum(before <= cap < after for _, before, after in series)
        cleared = sum(after <= cap < before for _, before, after in series)
        peak_day, _, peak = max(series, key=lambda point: point[2])
        table.append((names[i], "Linked" if linked else "Unlinked", _weight(series[-1][2]), _weight(peak),
                      peak_day, over[0] if over else "—", len(over), new, cleared))
    fields = ("Dependency", "Candidate", "Latest", "Peak", "First peak", "First over", "Over", "New", "Cleared")
    st.html(view._wrap(view._table("My split across 22 closes", fields, table)))
    st.caption(f"Over counts closes above {cap}% using exact values. New and cleared count crossings caused "
               "by this hypothetical split compared with unchanged holdings at the same closes. "
               "Each unknown link is shown both ways.")
