"""Score an owner's prospective chance for an inclusive quarterly forecast range."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re

from src import holdings_review as view


def valid(chance, low):
    """A blank is unscored. Zero is an explicit probability and needs a range."""
    return isinstance(chance, str) and (
        chance == "" or bool(low and re.fullmatch(r"(?:0|[1-9][0-9]?|100)", chance)))


@dataclass(frozen=True)
class Score:
    total: int
    below: int
    inside: int
    above: int
    expected: Decimal | None
    observed: Decimal | None
    brier: Decimal | None

    @property
    def matched(self):
        return self.below + self.inside + self.above


def score(rows):
    """Give one vote to each resolved forecast. Missing results affect neither mean."""
    total = below = inside = above = chances = squared = 0
    for entry, amount in rows:
        if not entry.range_confidence:
            continue
        total += 1
        if amount is None:
            continue
        distance = entry.range_distance(amount)
        below += distance < 0
        inside += distance == 0
        above += distance > 0
        p = int(entry.range_confidence)
        chances += p
        squared += (p - (100 if distance == 0 else 0)) ** 2
    count = below + inside + above
    if not count:
        return Score(total, 0, 0, 0, None, None, None)
    return Score(total, below, inside, above, Decimal(chances) / (100 * count),
                 Decimal(inside) / count, Decimal(squared) / (10_000 * count))


def recall(st, rows):
    result = score(rows)
    if result.matched:
        st.caption(f"Earlier range confidence · {result.matched} of {result.total} scored · "
                   f"Average confidence {result.expected:.1%} · {result.inside} inside ({result.observed:.1%}) · "
                   f"{result.below} below · {result.above} above. Would the same uncertainty apply this quarter?")
        for entry, amount in rows:
            if entry.range_confidence:
                outcome = entry.range_result(amount) if amount is not None else "Unscored"
                st.caption(f"{entry.end} · {entry.range_label} · {outcome}")
    elif result.total:
        st.caption("Earlier range confidence · No comparable results verified. Confidence remains unscored.")


def history(st, groups, labels, current):
    rows = []
    for (ticker, cik, basis, timing), closed in sorted(groups.items()):
        by_chance = defaultdict(list)
        for entry, amount in closed:
            if entry.range_confidence:
                actual = amount if amount is not None and current((ticker, cik)) else None
                by_chance[int(entry.range_confidence)].append((entry, actual))
        for chance, cases in sorted(by_chance.items()):
            result = score(cases)
            distribution = coverage = error = "—"
            if result.matched:
                distribution = f"{result.below} / {result.inside} / {result.above}"
                coverage = f"{result.observed:.1%}"
                error = f"{result.brier:.4f}"
            rows.append((ticker, labels[basis], timing, f"{chance}%", f"{result.matched} of {result.total}",
                         distribution, coverage, error))
    if not rows:
        return
    title = "How often did my forecast ranges hold?"
    st.markdown(f"**{title}**")
    st.caption("Compare the chance you locked with the share of results inside the range, including endpoints. "
               "Each Brier score averages the squared difference between your probability and the outcome "
               "(1 inside, 0 outside). Lower is better. A few outcomes cannot establish a pattern. "
               "Only closed quarters with a recorded chance count. Unverified results stay unscored.")
    headers = ("Holding", "Figure", "Timing", "My chance", "Scored / closed",
               "Below / inside / above", "Inside", "Brier score")
    st.html(view._wrap(view._table(title, headers, rows)))
