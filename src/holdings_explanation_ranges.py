"""Precommit two explanations' predictions for the same directly reported quarter."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_expectations import _BASES, _USD
from src.holdings_thesis_filings import _SALES, filing_prediction


def definition(item, link):
    if item.report.identity != link.identity:
        raise ValueError("Check the company for this prediction.")
    if link.test.startswith("Net income "):
        return "NetIncomeLoss"
    return item.period.facts["revenue"].definition[1]


@dataclass(frozen=True)
class Predictions:
    basis: str
    low: str
    high: str
    other_low: str
    other_high: str

    def __post_init__(self):
        if (not isinstance(self.basis, str) or self.basis not in _SALES | {"NetIncomeLoss"}
                or not all(isinstance(v, str) and _USD.fullmatch(v)
                           for v in (self.low, self.high, self.other_low, self.other_high))):
            raise ValueError("Use plain numbers with up to two decimal places.")
        a, b, c, d = self.values
        if a >= b or c >= d:
            raise ValueError("Each low must be below its high.")
        if (a, b) == (c, d):
            raise ValueError("Identical ranges cannot distinguish the explanations. Change a range or skip this test.")

    @property
    def values(self):
        return tuple(map(Decimal, (self.low, self.high, self.other_low, self.other_high)))

    def validate(self, link):
        subject = filing_prediction(link.test)[0]
        if (subject == "net income") != (self.basis == "NetIncomeLoss"):
            raise ValueError("The prediction and test use different measures.")
        if subject == "revenue" and min(self.values) < 0:
            raise ValueError("Use nonnegative amounts for revenue.")

    def preview(self):
        a, b, c, d = self.values
        left, right = max(a, c), min(b, d)
        if left > right:
            return "No overlap. A result in either range would fit just one prediction."
        shared = f"{left:,f}" if left == right else f"{left:,f} to {right:,f}"
        msg = f"Both explanations fit at {shared}."
        if (left, right) == (a, b):
            return msg + " No result can fit only the original explanation."
        if (left, right) == (c, d):
            return msg + " No result can fit only the alternative."
        return msg

    def fit(self, low, high):
        """For a point, pass the same amount twice. For an interval, report any overlap."""
        a, b, c, d = self.values
        return {(True, False): "Original only", (False, True): "Alternative only",
                (True, True): "Both", (False, False): "Neither"}[low <= b and high >= a, low <= d and high >= c]

    def assess(self, link, test):
        if not test:
            return "—", "Unknown · need comparable filings"
        subject = filing_prediction(link.test)[0]
        basis = "NetIncomeLoss" if test.subject == "net income" else test.revenue_basis
        if test.subject != subject or basis != self.basis:
            return "—", "Unknown · definition changed"
        a, b, c, d = self.values
        value = test.after
        verdict = self.fit(value, value)
        if subject == "operating margin":
            # A rounded actual exactly on a boundary could appear to reverse the result.
            shown = f"{value:,.4f}"
            rounded = Decimal(shown.replace(",", ""))
            if rounded in (a, b, c, d) and value != rounded:
                relation = "above" if value > rounded else "below"
                return f"Just {relation} {shown}%", verdict
            return f"{shown}%", verdict
        return f"USD {value:,f}", verdict


def _label(link, basis):
    if link.test.startswith("Operating margin "):
        return f"Operating margin (%) · {_BASES[basis]}"
    return f"{_BASES[basis]} (USD)"


def draft(st, latest, links, scope):
    if not st.checkbox("Give each explanation a predicted range", key=scope+"-ranges"):
        return ()
    bases = [definition(item, link) for item, link in zip(latest, links, strict=True)]
    return enter_ranges(st, bases, links, scope)


def enter_ranges(st, bases, links, scope):
    st.caption("Use the actual quarter’s level, even if both explanations predict growth. Enter full USD amounts "
               "or a margin percentage such as 12.5. Both endpoints count. No growth rates or changes.")
    predictions = []
    for basis, link in zip(bases, links, strict=True):
        if basis not in _SALES | {"NetIncomeLoss"}:
            st.caption(f"{link.ticker} · This definition cannot be tested. Skip the ranges or use another measure.")
            return
        st.text(f"{link.ticker} · {link.start} to {link.end} · {_label(link, basis)}", width="stretch")
        fields = []
        for name in ("Original", "Alternative"):
            for side, column in zip(("low", "high"), st.columns(2), strict=True):
                fields.append(column.text_input(f"{link.ticker} · {name} {side}", max_chars=20,
                                                key=_scope(scope, link, name, side)).strip())
        if not all(fields):
            continue
        try:
            pair = Predictions(basis, *fields)
            pair.validate(link)
        except ValueError as exc:
            st.caption(str(exc))
            continue
        st.caption(pair.preview())
        predictions.append(pair)
    if len(predictions) == len(links):
        return tuple(predictions)


def show(st, plan, readings):
    rows = []
    for link, pair in zip(plan.links, plan.predictions, strict=True):
        current, _ = readings[link.ticker]
        a, b, c, d = pair.values
        actual, verdict = pair.assess(link, current.test if current else None)
        rows.append((link.ticker, _label(link, pair.basis), f"{a:,f} to {b:,f}", f"{c:,f} to {d:,f}", actual, verdict))
    fields = ("Holding", "Quarterly level", "Original", "Alternative", "Filed", "Which ranges fit?")
    st.html(view._wrap(view._table("Competing explanations", fields, rows)))
    st.caption("Each row compares the unrounded result with both saved ranges, including endpoints. "
               "A fit cannot establish the cause. If both or neither fit, the result does not distinguish them.")
