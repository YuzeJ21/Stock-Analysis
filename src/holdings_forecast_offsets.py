"""Attribute annual accuracy to the selected forecasts and to cancellation of signed errors."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_estimate_benchmark import _amount

TITLE = "Did quarterly accuracy carry through to the full year?"


@dataclass(frozen=True)
class Errors:
    sales: Fraction
    annual: Fraction
    quarters: Fraction
    offset: Fraction


def _same_model(first, row):
    return (first.closing and first.closing == row.closing and first.saved == row.saved
            and first.filing == row.filing and first.report.identity == row.report.identity
            and first.entry.basis == row.entry.basis)


def replay(rows):
    """Use one common cutoff before any selected result and hold every other dollar constant."""
    if not rows or any(not _same_model(rows[0], r) for r in rows):
        raise ValueError("Use one holding, year and model save.")
    year = rows[0].closing
    basis = rows[0].entry.basis
    selected = {r.entry.end for r in rows}
    if len(selected) != len(rows) or any(r.report not in year.reports or not r.report.matches(r.entry) for r in rows):
        raise ValueError("Choose distinct locked estimates with their original reports.")
    cutoff = max(_utc_timestamp(r.entry.saved_at) for r in rows)
    if (any(_utc_timestamp(r.saved) >= _utc_timestamp(r.entry.saved_at) for r in rows)
            or cutoff >= min(r.report.accepted_at for r in rows)):
        raise ValueError("A selected result was public by the last lock. Compare these quarters separately.")
    known = sum(Fraction(q.figures[basis]) for q in year.reports if q.accepted_at <= cutoff)
    rest = Fraction(year.target) - sum(r.original for r in rows)
    reported_rest = Fraction(year.actual) - sum(Fraction(r.actual) for r in rows)
    if min(rest, reported_rest) < known:
        raise ValueError("The remaining sales cannot cover what was filed by the last lock. Check the annual model.")

    def errors(estimates):
        sales = rest + sum(estimates)
        annual = abs(sales - Fraction(year.actual))
        quarters = sum(abs(estimate - Fraction(r.actual)) for r, estimate in zip(rows, estimates, strict=True))
        return Errors(sales, annual, quarters, quarters + abs(rest - reported_rest) - annual)

    return (errors([r.original for r in rows]), errors([Fraction(r.entry.usd) for r in rows]),
            rest, reported_rest)


def _money(value, signed=False):
    value = Fraction(value)
    if 0 < abs(value) < Fraction(1, 200):
        return ("−" if value < 0 else "+" if signed else "") + "<$0.01"
    return view.money(_amount(value), signed=signed)


def render(st, selected, scores, token):
    if not st.checkbox("Would using my estimate have improved annual sales accuracy?", key=token):
        return
    others = {r.entry.end: r for r in scores if r is not selected and _same_model(selected, r)}
    rows = [selected]
    if others:
        dates = st.multiselect("Include other quarters using this same saved model", tuple(others), key=token+"-more")
        rows.extend(others[day] for day in dates)
    try:
        model, mine, rest, actual = replay(rows)
    except ValueError as exc:
        st.caption(str(exc))
        return

    details = [(r.entry.end, r.entry.saved_at, _money(r.original), _money(Fraction(r.entry.usd)), _money(r.actual))
               for r in sorted(rows, key=lambda r: r.entry.end)]
    details.append(("All other sales", "Held fixed", _money(rest), _money(rest), _money(actual)))
    details.append(("Full year", selected.closing.filing["period_end"], _money(model.sales), _money(mine.sales),
                    _money(selected.closing.actual)))
    st.html(view._wrap(view._table("Annual sales with the selected forecasts",
                                   ("Period", "Locked UTC or year end", "Model mix", "My replay", "Reported"), details)))
    gains = (model.quarters - mine.quarters, mine.offset - model.offset, model.annual - mine.annual)
    labels = ("Selected quarters · sum of absolute errors", "Errors that offset each other", "Full-year absolute error")
    table = [(label, _money(before), _money(after), _money(gain, True))
             for label, before, after, gain in zip(labels, (model.quarters, model.offset, model.annual),
                                                   (mine.quarters, mine.offset, mine.annual), gains, strict=True)]
    st.html(view._wrap(view._table(TITLE, ("Measure", "Model mix", "My replay", "Contribution to savings"), table)))
    if gains[2] > 0 and gains[0] <= 0:
        st.caption("Annual error fell because opposite errors cancelled. The selected quarterly estimates "
                   "did not reduce total quarterly error.")
    elif gains[2] <= 0 and gains[0] > 0:
        st.caption("The selected quarters improved, but less cancellation erased that gain for the full year.")
    st.caption("This hypothetical replay replaces only the selected sales amounts. All locks must precede the first "
               "selected filing. Full-year error saved equals quarterly error saved plus the change in offsetting "
               "errors, calculated before rounding. The remaining sales are one combined balance.")
    for row in rows[1:]:
        with st.container(horizontal=True):
            for q in (row.prior, row.report):
                st.link_button("Verify 10-Q · "+q.period.end, q.period.source_url, key=token+q.period.end)
