"""Compare frequency, stock weight and depth of joint shortfalls on a fixed earlier fit."""
from dataclasses import dataclass
from itertools import combinations, permutations
from math import fsum, prod

from src import holdings_review as view
from src.holdings_adjusted_moves import adjusted_windows, points
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_profile import ambiguous_position_ids
from src.holdings_value_change import confirmed_opening


@dataclass(frozen=True)
class Day:
    index: int
    names: tuple
    weight: float
    effect: float


@dataclass(frozen=True)
class Period:
    days: tuple

    @property
    def contribution(self):
        return fsum(d.effect for d in self.days)/10

    @property
    def factors(self):
        if not self.days:
            return None
        weight = fsum(d.weight for d in self.days)
        return (len(self.days)/10, weight/len(self.days), fsum(d.effect for d in self.days)/weight)


def periods(window, pair=()):
    """Exclude the first of 21 test days. Take the union of joint misses on each remaining day."""
    if pair and not set(pair) <= window.stocks.keys():
        return
    result = []
    for start in (1, 11):
        days = []
        for i in range(start, start+10):
            names = tuple(sorted(k for k in pair or window.stocks if window.stocks[k].moves[i].gap < 0))
            if len(names) < 2:
                continue
            weight = fsum(window.weights[k][i] for k in names)
            effect = fsum(window.weights[k][i]*window.stocks[k].moves[i].gap for k in names)
            days.append(Day(i, names, weight, effect))
        result.append(Period(tuple(days)))
    return tuple(result)


def explain(before, after):
    """Average the three factor effects over all six orders. Never invent conditional statistics."""
    start, end = before.factors, after.factors
    if start is None or end is None:
        return
    effects = [[], [], []]
    for order in permutations(range(3)):
        values = list(start)
        for j in order:
            previous = prod(values)
            values[j] = end[j]
            effects[j].append(prod(values)-previous)
    return tuple(fsum(group)/6 for group in effects)


def opening_fit(profile, result, checks, benchmarks, fund, window, now):
    earlier = confirmed_opening(profile.history, result, "21")
    if not earlier:
        return None, "No confirmed opening sheet for the 21-session comparison."
    if ambiguous_position_ids(p.identity for p in (*earlier.positions, *profile.positions)):
        return None, "Resolve issuer or symbol changes before comparing quantities."
    if {p.identity: p.shares for p in earlier.positions} == {p.identity: p.shares for p in profile.positions}:
        return None, "Opening and latest quantities match."
    old = analyze_holdings(earlier.positions, checks, today=now.date(), benchmarks=benchmarks,
                           positions_as_of=earlier.as_of)
    fits, _ = adjusted_windows(old, checks, benchmarks, now=now)
    fit = fits.get(fund)
    if not fit or fit.dates != window.dates or fit.fund != window.fund:
        return None, "All opening holdings, including former names, need 85 matching post-split closes."
    return fit, ""


def _trend(label, series):
    before, after = series
    effects = explain(before, after)
    return (label, len(before.days), len(after.days), points(before.contribution), points(after.contribution),
            *(tuple(map(points, effects)) if effects else ("—",)*3),
            points(after.contribution-before.contribution))


def _persisting(series):
    return bool(series and any(len(period.days) for period in series))


def _compare(st, window, earlier, series):
    prior = {(): periods(earlier)}
    for pair in combinations(sorted(earlier.stocks), 2):
        prior[pair] = periods(earlier, pair)
    rows = []
    for pair in sorted(prior.keys() | series.keys()):
        old, new = prior.get(pair), series.get(pair)
        if pair and not (_persisting(old) or _persisting(new)):
            continue
        status = "Added pair" if not old else "Former pair" if not new else "In both"
        a, b = (p.contribution for p in old) if old else (0., 0.)
        c, d = (p.contribution for p in new) if new else (0., 0.)
        rows.append((" / ".join(pair) or "All joint days", status, points(a), points(b-a), points(d-b),
                     points(d), points(d-a), points(d-c)))
    fields = ("Group", "Membership", "Earlier · opening", "Time at opening shares", "Share effect · recent",
              "Recent · latest", "Combined change", "Time at latest shares")
    st.html(view._wrap(view._table("What changed with the position sheet?", fields, rows)))
    st.caption(f"First move from the earlier to the recent window at opening quantities as of {window.dates[63]}. "
               "Then apply latest quantities to the same recent dates. An absent pair contributes zero to that "
               "sheet. The final column compares dates at latest quantities. Intermediate trades are unknown.")


def render(st, profile, result, checks, benchmarks, fund, window, now):
    if not st.checkbox("Are joint shortfalls becoming more frequent or more costly?", key="hp-gap-trends"):
        return
    series = {(): periods(window)}
    series.update({pair: periods(window, pair) for pair in combinations(sorted(window.stocks), 2)})
    visible = {key: value for key, value in series.items() if not key or _persisting(value)}
    labels = {" / ".join(key) or "All joint days": value for key, value in visible.items()}
    rows = [_trend(label, value) for label, value in labels.items()]
    fields = ("Group", "Earlier days", "Recent days", "Earlier effect", "Recent effect",
              "Frequency", "Weight", "Gap depth", "Change")
    st.html(view._wrap(view._table(f"Joint shortfall trends vs {fund}", fields, rows)))
    st.caption(f"Ten sessions ending {window.dates[74]} vs ten ending {window.dates[84]}, using the same earlier "
               "fit and latest quantities. Each effect averages daily contributions over all ten sessions, "
               "including zero on days without a joint gap. All joint days counts each stock once when at least "
               "two miss. Individual pair rows overlap.")
    st.caption("Change is split across frequency, average prior weight on joint days and the weighted gap of "
               "the affected stocks. Each effect averages all six orders of changing those inputs. A dash means "
               "one period has no joint days. Negative effects deepen the shortfall.")
    earlier, issue = opening_fit(profile, result, checks, benchmarks, fund, window, now)
    if earlier:
        _compare(st, window, earlier, series)
    else:
        st.caption(issue)
    if not _persisting(series[()]):
        return
    choice = st.selectbox("Inspect joint days behind the trend", list(labels), key=_scope(fund, window, "trend"))
    rows = []
    for period, group in zip(("Earlier", "Recent"), labels[choice], strict=True):
        for d in group.days:
            rows.append((window.dates[64+d.index], period, ", ".join(d.names), view.pct(100*d.weight, signed=False),
                         points(d.effect/d.weight), points(d.effect), points(window.basket[d.index].gap)))
    fields = ("Close", "Period", "Below fit", "Prior weight", "Group gap", "Group effect", "Portfolio gap")
    st.html(view._wrap(view._table("Joint shortfall dates at latest quantities", fields, rows)))
