"""Separate persistent forecast errors from changes in coverage across reviewed business links."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_drivers import reviewed_business_groups
from src.holdings_estimate_benchmark import Score, _pp
from src.holdings_linked_sales import memberships
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices

TITLE = "Repeated errors on the same linked holdings"


def window(row):
    return row.entry.start, row.entry.end, row.prior.period.start, row.prior.period.end


def adjacent(first, last):
    return all(_iso_date(first[i+1])+timedelta(days=1) == _iso_date(last[i]) for i in (0, 2))


def error(row, mine):
    """Signed error in points of growth, independent of the scale of each business."""
    estimate = Fraction(row.entry.usd) if mine else row.original
    return 100 * (estimate - Fraction(row.actual)) / Fraction(row.previous)


@dataclass(frozen=True)
class Pair:
    first: Score | None
    last: Score | None

    @property
    def coverage(self):
        if not self.first:
            return "Latest only" if self.last else "Neither"
        if not self.last:
            return "Earlier only"
        if (self.first.entry.basis != self.last.entry.basis or self.first.report.identity != self.last.report.identity
                or self.first.report.accepted_at >= self.last.report.accepted_at
                or self.first.prior.accepted_at >= self.last.prior.accepted_at
                or not adjacent(window(self.first), window(self.last))):
            return "Incompatible"
        return "Both"

    def pattern(self, mine):
        if self.coverage != "Both":
            return "—"
        a, b = error(self.first, mine), error(self.last, mine)
        if a > 0 and b > 0:
            return "High twice"
        if a < 0 and b < 0:
            return "Low twice"
        return "Includes exact" if not a or not b else "Changed sides"

    @property
    def gain(self):
        if self.coverage == "Both":
            return (self.first.advantage + self.last.advantage) / 2


def paired(scores, members, prior, latest):
    available = {}
    for row in scores:
        key = row.report.identity
        if (key in members and key == (row.entry.ticker, row.entry.sec_cik)
                and members[key] < _utc_timestamp(row.entry.saved_at)):
            available.setdefault((key, window(row)), []).append(row)

    def unique(key, period):
        choices = available.get((key, period), ())
        return choices[0] if len(choices) == 1 else None

    return {key: Pair(unique(key, prior), unique(key, latest)) for key in members}


def _summary(st, comparisons, values):
    def describe(keys):
        names = {key[0] for key in keys}
        suffix = f" · {scenario_weight(stock_exposure(values, names)[1])}" if values else ""
        return (", ".join(sorted(names)) or "None") + suffix

    rows = []
    for label, pairs in comparisons.items():
        complete = {k: p for k, p in pairs.items() if p.coverage == "Both"}
        for mine in (True, False):
            high = [k for k, p in complete.items() if p.pattern(mine) == "High twice"]
            low = [k for k, p in complete.items() if p.pattern(mine) == "Low twice"]
            closer = [k for k in high + low if (complete[k].gain > 0 if mine else complete[k].gain < 0)]
            rows.append((label, "My estimates" if mine else "Model mix", describe(high), describe(low),
                         describe(closer), describe(pairs.keys()-complete.keys())))
    fields = ("Link", "Source", "High twice", "Low twice", "Of these, smaller mean error", "No matched pair")
    st.html(view._wrap(view._table(TITLE, fields, rows)))


def _detail(st, pairs, token):
    rows = []
    for key, pair in sorted(pairs.items()):
        errors = [_pp(error(row, True)) if row else "—" for row in (pair.first, pair.last)]
        rows.append((key[0], pair.coverage, *errors, pair.pattern(True), pair.pattern(False),
                     _pp(pair.gain) if pair.gain is not None else "—"))
    fields = ("Holding", "Coverage", "My earlier error", "My latest error", "Mine", "Model mix", "Mean error saved")
    st.html(view._wrap(view._table("Which estimates helped?", fields, rows)))
    st.caption("Signed errors are forecast minus reported sales as points of year-over-year growth. "
               "Positive mean error saved means your estimates were closer on average across these two quarters. "
               "Two similar errors alone cannot establish bias or a common cause.")
    choices = {k[0]: pair for k, pair in pairs.items() if pair.coverage == "Both"}
    if not choices:
        return
    name = st.selectbox("Check both forecasts for", sorted(choices), key=token+"-stock")
    selected = choices[name]
    with st.expander("Compare the two original decisions"):
        for row in (selected.first, selected.last):
            st.text(f"{name} · {row.entry.end} · DCF saved {row.saved} · Forecast locked {row.entry.saved_at}\n"
                    f"Estimate {view.exact_usd(Decimal(row.entry.usd))} · Reported {view.exact_usd(row.actual)} · "
                    f"Model error {_pp(error(row, False))} · Error saved {_pp(row.advantage)}", width="stretch")
            if row.entry.reason:
                st.text(f"Earlier reasoning · {row.entry.reason}", width="stretch")
            with st.container(horizontal=True):
                for source in (row.prior, row.report):
                    st.link_button(f"{name} · 10-Q · {source.period.end}", source.period.source_url,
                                   key=_scope(token, name, row.entry.end, source.period.end))


def render(st, profile, root, context, summaries, scores, token):
    keys = {p.identity for p in profile.positions}
    values, day = _prices(profile, context["checks"], context["now"])
    groups = reviewed_business_groups(st, root, profile, summaries, keys, context["now"],
                                     prefix="hp-forecast-errors", inputs=(token, scores, values, day),
                                     explanation="Only estimates locked after each reviewed link count. The annual "
                                                 "models may be older. These are current holdings.")
    if not groups:
        if groups == ():
            st.caption("Select a current business link to compare forecast errors.")
        return
    sets = memberships(groups)
    windows = {window(r) for r in scores if any(r.report.identity in m for m in sets.values())}
    choices = sorted(((a, b) for a in windows for b in windows if adjacent(a, b)), reverse=True)
    if not choices:
        st.caption("Need two consecutive direct quarters with consecutive year-ago comparisons.")
        return
    for i, group in enumerate(groups, 1):
        st.text(f"#{i} · {group.event} · Saved {group.saved_at}", width="stretch")
    scope = _scope(token, groups)
    prior, latest = st.selectbox("Compare forecast periods", choices, key=scope+"-periods",
                                 format_func=lambda p: f"{p[0][1]} and {p[1][1]} · prior {p[0][3]} and {p[1][3]}")
    comparisons = {label: paired(scores, members, prior, latest) for label, members in sets.items()}
    _summary(st, comparisons, values)
    st.caption((f"Weights use all confirmed stocks at the {day} close. " if values else "Stock weights unavailable. ")
               + "Each row checks two consecutive quarters on the same revenue basis. The combined view uses "
               "the latest selected link date for each holding and counts it once. The closer column uses mean "
               "absolute growth error and excludes ties.")
    label = st.selectbox("Inspect linked forecast errors", tuple(sets), index=len(sets)-1, key=scope+"-which")
    _detail(st, comparisons[label], _scope(scope, label, prior, latest))
