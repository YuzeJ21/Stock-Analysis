"""Look for an in-range sales result nearer the downside replay that would not prompt review."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import ceil, floor

from src import holdings_expectations as forecasts, holdings_guidance as guidance, holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_fundamentals import quarter_sources
from src.holdings_plan_guidance import _retrospective
from src.holdings_quarter_requirements import _bands, _next
from src.holdings_sales_pace import Window, _match
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices

TITLE = "Could a weaker result fit both ranges?"
_UNMEASURED = "No joint test"


def ceiling(case, revised, prior):
    """Largest whole cent strictly closer to the lower path, without exhausting it prematurely."""
    if not 0 < revised < case.target or prior <= 0 or case.year.filed > revised:
        raise ValueError("Need a lower repeat path with a positive prior-quarter comparison.")
    midpoint = (Fraction(case.target) + Fraction(revised)) * Fraction(prior) / (2 * Fraction(case.base))
    room = Fraction(revised) - Fraction(case.year.filed)
    return Decimal(min(ceil(midpoint * 100)-1, floor(room * 100))) / 100


def _interval(low, high):
    if low > high:
        return "None"
    return view.exact_usd(low) if low == high else f"{view.exact_usd(low)} to {view.exact_usd(high)}"


def _unchecked(entry, low, high):
    if entry.review_when == "Below":
        low = max(low, Decimal(entry.review_usd))
    elif entry.review_when == "Above":
        high = min(high, Decimal(entry.review_usd))
    return low, high


@dataclass(frozen=True)
class Next:
    start: str
    end: str
    entry: object
    versions: tuple
    prior: object
    maximum: Decimal

    def joint(self, guide):
        entry = self.entry
        if (not entry or not entry.low_usd or Decimal(entry.low_usd) < 0 or not guide
                or guide.withdrawn or _retrospective(guide)):
            return _UNMEASURED, "—"
        low, high = max(Decimal(entry.low_usd), Decimal(guide.low)), min(Decimal(entry.high_usd), Decimal(guide.high))
        if low > high:
            return "Ranges apart", "None"
        high = min(self.maximum, high)
        if low > high:
            return "Outside overlap", "None"
        if not entry.review_when:
            return "No rule", _interval(low, high)
        low, high = _unchecked(entry, low, high)
        return ("Can slip through", _interval(low, high)) if low <= high else ("Rule covers", "None")

    @property
    def latest(self):
        return self.joint(self.versions[-1] if self.versions else None)

    @property
    def original(self):
        return self.joint(guidance._at_lock(self.versions, self.entry) if self.entry else None)


def prepare(case, pace, revised, estimates, outlooks, issuer, source, checked, now):
    if len(pace.pairs) >= 3:
        raise ValueError("Next check is the full year. No fourth quarter inferred.")
    start, end, entry, versions = _next(case.year, estimates, outlooks, now)
    try:
        prior, amount = _match(Window(start, end), case, pace.pairs[-1].prior, issuer, source, checked, now)
        if pace.previous + amount > case.base:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError):
        raise ValueError("Check the next prior-year 10-Q and its annual sales basis.") from None
    return Next(start, end, entry, tuple(versions), prior, ceiling(case, revised, amount))


def _detail(st, item, token):
    st.text(f"Sales from {item.start} to {item.end} · Prior sales "
            f"{view.exact_usd(item.prior.figures[item.prior.period.facts['revenue'].definition[1]])}",
            width="stretch")
    st.link_button(f"Prior 10-Q · {item.prior.period.end}", item.prior.period.source_url, key=token+"-prior")
    bands = _bands(st, item.entry, item.versions, token)
    rows = []
    for label, low, high in bands:
        if label == "Latest guidance" and _retrospective(item.versions[-1]):
            st.caption("Latest guidance recorded after the forecasting window. Excluded from this test.")
            continue
        portion = min(item.maximum, high)
        unchecked = "No rule"
        if item.entry and item.entry.review_when:
            unchecked = _interval(*_unchecked(item.entry, low, portion))
        rows.append((label, _interval(low, high), _interval(low, portion), unchecked))
    if rows:
        fields = ("Source", "Original USD", "Repeat nearer", "Of that, outside the rule")
        st.html(view._wrap(view._table("Where the review condition leaves room", fields, rows)))
    st.caption("Both guidance versions use today’s model and the same locked rule. At lock means recorded before "
               "your estimate was saved. Later guidance cannot establish what you knew at the time. "
               "The test does not change your reason, rule or review date.")


def render(st, root, profile, context, history, matches, cases, results):
    try:
        estimates, _ = forecasts.expectations(root)
        outlooks, _ = guidance.saved_guidance(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Check private forecasts and recorded guidance before testing review rules.")
        return
    if estimates and st.checkbox("Which weaker results actually went unflagged?", key="hp-repeat-observed"):
        from src.holdings_repeat_observed import render as observed
        observed(st, matches, results, estimates, outlooks, profile.revision)
    checks, rows = {}, []
    for key, (case, pace) in matches.items():
        name = key[0]
        revised = results[name].revised
        if revised >= case.target:
            continue
        saves = history[key]
        source = quarter_sources({key: saves[0]}, {key: saves})[key]
        try:
            item = prepare(case, pace, revised, estimates, outlooks, context["issuers"][key], source,
                           cases[name].inventory, context["now"])
        except ValueError as exc:
            st.caption(f"{name} · {exc}")
            continue
        checks[name] = item
        rows.append((name, item.end, view.exact_usd(item.maximum), item.original[0], *item.latest))
    if not rows:
        st.caption("Need a lower repeat path, a matched prior quarter and a dated next-quarter estimate or guidance.")
        return
    fields = ("Stock", "Next end", "Repeat nearer up to", "At lock", "Latest", "Inside both without a trigger")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Test the next quarter alone using its prior-year share of sales. The upper limit excludes midpoint "
               "ties and caps sales at what remains of the lower annual path. Whole USD cents, inclusive. "
               "A rule covers the overlap only when it would catch every weaker result inside both ranges. "
               "A closed quarter still needs its filing.")
    values, day = _prices(profile, context["checks"], context["now"])
    if values:
        weights = {}
        for name in values:
            status = checks[name].latest[0] if name in checks else _UNMEASURED
            weights.setdefault(status, []).append(name)
        table = [(status, ", ".join(names), scenario_weight(stock_exposure(values, names)[1]))
                 for status, names in weights.items()]
        st.html(view._wrap(view._table("Stock weight by earnings review coverage", ("Latest", "Holdings", "Weight"),
                                      table)))
        st.caption(f"All confirmed stocks at the {day} close. No joint test includes holdings without a lower "
                   "scenario or both current ranges. These weights describe coverage, not expected losses.")
    token = _scope(profile.revision, checks, results)
    name = st.selectbox("Trace a next-quarter review rule", tuple(checks), key=token+"-trace")
    _detail(st, checks[name], token+"-"+name)
