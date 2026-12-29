"""Reprice the same rate shock using earlier and current capital reviews at one stock mix."""
from dataclasses import dataclass
from fractions import Fraction
from itertools import permutations
from math import isfinite

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_dcf_rates import stress
from src.holdings_equity_changes import _pinned, _previous
from src.holdings_scenarios import scenario_weight
from src.valuation import discount_projected_fcfs


@dataclass(frozen=True)
class Revision:
    previous: bool
    current: bool
    contributions: tuple
    flags: tuple

    @property
    def status(self):
        if self.previous != self.current:
            return "Newly flagged" if self.current else "Cleared"
        return "Flagged both" if self.current else "Below both"


def decompose(flags):
    """Attribute the binary flag over all six change orders, including offsetting changes."""
    if len(flags) != 8 or flags[0] is None or flags[7] is None:
        return
    if None in flags:
        return Revision(flags[0], flags[7], (), flags)
    effects = [0, 0, 0]
    for order in permutations(range(3)):
        prior = 0
        for i in order:
            updated = prior | (1 << i)
            effects[i] += int(flags[updated])-int(flags[prior])
            prior = updated
    return Revision(flags[0], flags[7], tuple(Fraction(x, 6) for x in effects), flags)


def _pair(path, terms, shock):
    def value(rate, growth):
        flows, _, terminal = discount_projected_fcfs(path.model["projected_fcfs"], wacc=rate, terminal_growth=growth)
        result = sum(flows)+terminal
        if not isfinite(result) or result <= 0:
            raise ValueError("Check this model’s cash flows.")
        return Fraction(str(result))
    return value(terms.inputs["wacc"], terms.inputs["terminal_growth"]), value(shock.wacc, shock.growth)


def impact(old, current, first, last, rise, cut, decline):
    models = old, current
    shocks = tuple(stress(case, rise, cut) for case in models)
    pairs = {i: _pair(models[i & 1], models[i >> 1], shocks[i >> 1]) for i in range(4)}
    for i, s in zip((0, 3), shocks, strict=True):
        if pairs[i] != (Fraction(str(s.original)), Fraction(str(s.ending))):
            raise ValueError("Cannot reproduce an endpoint.")
    flags = []
    for capital in (first, last):
        net = Fraction(capital.net)
        for original, ending in pairs.values():
            flags.append(None if original <= net else
                         (original-ending)*100 >= (original-net)*Fraction(str(decline)))
    return decompose(tuple(flags))


def evaluate(rows, cases, history, context, state, profile, cutoff, rise, cut, decline):
    matched = {}
    for p in profile.positions:
        key, name = p.identity, p.ticker
        records = [r for r in rows if r.identity == key]
        first = next((r for r in reversed(records) if _utc_timestamp(r.saved_at) <= cutoff), None)
        if first is None or name not in cases:
            continue
        last, current = records[-1], cases[name]
        if (not last.matches(key, current) or _utc_timestamp(last.saved_at) > context["now"]
                or _utc_timestamp(first.model_saved) > _utc_timestamp(last.model_saved)):
            continue
        saves = history.get(key, ())
        try:
            earlier, later = _pinned(first, saves), _pinned(last, saves)
            if not earlier or not later:
                continue
            old = _previous(first, current, earlier, later, saves, context, state, profile.revision)
            if old and (row := impact(old, current, first.capital, last.capital, rise, cut, decline)):
                matched[name] = row, first, last
        except (ValueError, ArithmeticError, KeyError, TypeError, AttributeError, IndexError):
            continue
    return matched


def contributions(values, matched):
    totals = [Fraction(0)]*4
    denominator = sum(map(Fraction, values.values()))
    for name, (revision, _, _) in matched.items():
        weight = 100*Fraction(values[name])/denominator
        if not revision.contributions:
            totals[-1] += weight*(int(revision.current)-int(revision.previous))
        for i, fraction in enumerate(revision.contributions):
            totals[i] += weight*fraction
    return tuple(totals)


def render(st, rows, cases, history, context, profile, basket, rise, cut, decline, token):
    names = {p.identity for p in profile.positions if p.ticker in cases}
    stamps = sorted({_utc_timestamp(r.saved_at) for r in rows if r.identity in names}, reverse=True)
    if len(stamps) < 2 or not st.checkbox("What changed my portfolio’s exposure to financing stress?",
                                         key=token+"-exposure-review"):
        return
    st.caption("Compare each holding’s last saved capital review through one date with its latest review. "
               "The latest must match the current verified DCF. A holding with no revision can use one review "
               "twice. Both sides use today’s stock mix and the same rate shock. Unsaved inputs are excluded.")
    cutoff = st.selectbox("Earlier capital reviews through (UTC)", [s.isoformat() for s in stamps[1:]], index=None,
                          key=_scope(token, stamps))
    if not cutoff:
        return
    matched = evaluate(rows, cases, history, context, st.session_state, profile, _utc_timestamp(cutoff),
                       rise, cut, decline)
    if not matched:
        st.caption("No pair of verified reviews with positive initial common value under these inputs.")
        return
    values = stock_values(basket["positions"])
    unknown = values.keys()-matched.keys()

    def weight(group):
        return scenario_weight(stock_exposure(values, group)[1])

    before = {n for n, (r, _, _) in matched.items() if r.previous}
    after = {n for n, (r, _, _) in matched.items() if r.current}
    st.text(f"Flagged stock weight among matched reviews · {weight(before)} → {weight(after)}\n"
            f"Unmeasured · {weight(unknown)} · {', '.join(sorted(unknown)) or 'None'}", width="stretch")
    listing = [(n, a.saved_at, b.saved_at, r.status, weight([n])) for n, (r, a, b) in matched.items()]
    st.html(view._wrap(view._table("Exposure across saved capital reviews",
                                  ("Company", "Earlier UTC", "Latest UTC", "Effect", "Stock weight"), listing)))
    labels = ("Operating cash flows", "Discount rates and terminal growth", "Net claims", "Unattributed change")
    effects = contributions(values, matched)
    listing = [(label, view.pct(float(amount), unit=" pp")) for label, amount in zip(labels, effects, strict=True)]
    listing.append(("Change from matched reviews", view.pct(float(sum(effects)), unit=" pp")))
    st.html(view._wrap(view._table("Why the flagged weight changed", ("Changed input", "Stock weight effect"), listing)))
    st.caption(f"All stocks at {basket['as_of']} closes form the denominator. A decline of at least {decline:g}% "
               "in a positive starting common residual flags the company. Each effect averages all six orders of "
               "changing the inputs. If a mixed case has no positive starting residual, its company's net change "
               "stays unattributed. Share count cancels in a percentage decline with fixed shares within each shock.")
    choice = st.selectbox("Inspect the financing combinations for", list(matched), key=_scope(token, cutoff, matched))
    r, a, b = matched[choice]
    st.text(f"Earlier basis · {a.basis}\nLatest basis · {b.basis}", width="stretch")
    options = []
    for i, flag in enumerate(r.flags):
        fields = tuple("Latest" if i & bit else "Earlier" for bit in (1, 2, 4))
        options.append((*fields, "Unknown" if flag is None else "Flagged" if flag else "Below"))
    st.html(view._wrap(view._table(f"What would change the flag for {choice}?",
                                  ("Cash flows", "Rate pair", "Net claims", "Result"), options)))
    st.caption("Mixed cases isolate changes in assumptions. They were never saved as historical forecasts.")
